using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;

public sealed class OfflineNativeDisplayProjectionV1 {
    private sealed class RefComparer : IEqualityComparer<object> {
        public new bool Equals(object x, object y) { return Object.ReferenceEquals(x, y); }
        public int GetHashCode(object x) { return RuntimeHelpers.GetHashCode(x); }
    }
    private readonly object engine;
    private readonly object manager;
    private readonly MethodInfo unitClone;
    private readonly Type unitType;
    private readonly Dictionary<object,object> copies = new Dictionary<object,object>(new RefComparer());
    private readonly Dictionary<string,int> shared = new Dictionary<string,int>();
    private static readonly MethodInfo memberwise = typeof(object).GetMethod("MemberwiseClone", BindingFlags.Instance | BindingFlags.NonPublic);
    public int ClonedObjects { get { return copies.Count; } }
    public int ClonedUnits { get; private set; }
    public Dictionary<string,int> SharedBoundaries { get { return shared; } }

    public OfflineNativeDisplayProjectionV1(object engine, object manager, MethodInfo unitClone) {
        this.engine = engine; this.manager = manager; this.unitClone = unitClone;
        this.unitType = unitClone.DeclaringType;
    }
    private static FieldInfo[] Fields(Type t) {
        List<FieldInfo> result = new List<FieldInfo>();
        for(Type current=t; current!=null; current=current.BaseType)
            result.AddRange(current.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly));
        result.Sort(delegate(FieldInfo a, FieldInfo b) {
            int c=String.CompareOrdinal(a.DeclaringType.FullName,b.DeclaringType.FullName);
            return c!=0?c:a.MetadataToken.CompareTo(b.MetadataToken);
        });
        return result.ToArray();
    }
    private static bool Atomic(Type t) {
        return t.IsPrimitive || t.IsEnum || t==typeof(string) || t==typeof(decimal) ||
            t==typeof(DateTime) || t==typeof(DateTimeOffset) || t==typeof(TimeSpan) ||
            t==typeof(Guid) || t==typeof(IntPtr) || t==typeof(UIntPtr);
    }
    private string Boundary(object value) {
        Type t=value.GetType();
        if(Object.ReferenceEquals(value,engine)) return "authoritative-engine";
        if(Object.ReferenceEquals(value,manager)) return "external-manager";
        if(value is Type || value is MemberInfo || value is Assembly || value is Module)
            return "immutable-reflection";
        string ns=t.Namespace??"";
        if(ns.StartsWith("Proto.Design",StringComparison.Ordinal)) return "frozen-design-row";
        if(ns.StartsWith("Google.Protobuf.Reflection",StringComparison.Ordinal) ||
           t.FullName=="Google.Protobuf.ByteString") return "immutable-protobuf-metadata";
        for(Type current=t;current!=null;current=current.BaseType)
            if(current.FullName=="UnityEngine.Object") return "external-unity-presentation";
        return null;
    }
    private void RecordBoundary(string kind, Type t) {
        string key=kind+":"+t.FullName;
        int count;shared.TryGetValue(key,out count);shared[key]=count+1;
    }
    public object Clone(object value) {
        if(value==null) return null;
        Type t=value.GetType();
        if(Atomic(t)) return value;
        string boundary=Boundary(value);
        if(boundary!=null) { RecordBoundary(boundary,t);return value; }
        object existing;
        if(!t.IsValueType && copies.TryGetValue(value,out existing)) return existing;
        Delegate callback=value as Delegate;
        if(callback!=null) {
            Delegate combined=null;
            foreach(Delegate item in callback.GetInvocationList()) {
                object target=Clone(item.Target);
                Delegate next=item.Target==null?Delegate.CreateDelegate(t,item.Method,true):Delegate.CreateDelegate(t,target,item.Method,true);
                combined=Delegate.Combine(combined,next);
            }
            copies.Add(value,combined);return combined;
        }
        Array array=value as Array;
        if(array!=null) {
            Array clone=(Array)array.Clone();copies.Add(value,clone);
            if(array.Rank!=1 || array.GetLowerBound(0)!=0) throw new InvalidOperationException("Unsupported native projection array shape");
            if(!Atomic(t.GetElementType()))
                for(int i=0;i<array.Length;i++) clone.SetValue(Clone(array.GetValue(i)),i);
            return clone;
        }
        object result=unitType.IsAssignableFrom(t)?unitClone.Invoke(value,new object[0]):memberwise.Invoke(value,new object[0]);
        if(!t.IsValueType) copies.Add(value,result);
        if(unitType.IsAssignableFrom(t)) ClonedUnits++;
        foreach(FieldInfo field in Fields(t)) {
            object original=field.GetValue(value);
            object projected=Clone(original);
            if(!Object.ReferenceEquals(original,projected)) field.SetValue(result,projected);
        }
        return result;
    }
    public bool AllMutableCopiesAreIndependent() {
        foreach(KeyValuePair<object,object> pair in copies)
            if(Object.ReferenceEquals(pair.Key,pair.Value)) return false;
        return true;
    }
    public int VerifyClonedCollectionLookups() {
        int checks=0;
        // Raw dictionary/HashSet entries cache key hash codes. A native graph
        // keyed by reference identity would need a deliberate rehash rather
        // than a blind field copy. Fail closed if any cloned lookup changes.
        foreach(KeyValuePair<object,object> pair in copies) {
            IDictionary source=pair.Key as IDictionary;
            IDictionary target=pair.Value as IDictionary;
            if(source!=null && target!=null) {
                foreach(DictionaryEntry entry in source) {
                    if(!target.Contains(Clone(entry.Key))) throw new InvalidOperationException("Native projection dictionary key requires rehash: "+source.GetType().FullName);
                    checks++;
                }
                continue;
            }
            Type t=pair.Key.GetType();
            if(t.IsGenericType && t.GetGenericTypeDefinition()==typeof(HashSet<>)) {
                MethodInfo contains=t.GetMethod("Contains",new Type[]{t.GetGenericArguments()[0]});
                foreach(object item in (IEnumerable)pair.Key) {
                    if(!(bool)contains.Invoke(pair.Value,new object[]{Clone(item)}))
                        throw new InvalidOperationException("Native projection HashSet key requires rehash: "+t.FullName);
                    checks++;
                }
            }
        }
        return checks;
    }
    public string Fingerprint(object root) {
        using(MemoryStream memory=new MemoryStream())
        using(BinaryWriter writer=new BinaryWriter(memory,Encoding.UTF8,true)) {
            Dictionary<object,int> seen=new Dictionary<object,int>(new RefComparer());
            WriteState(writer,root,seen,true);
            writer.Flush();
            using(SHA256 sha=SHA256.Create()) {
                return BitConverter.ToString(sha.ComputeHash(memory.ToArray())).Replace("-","");
            }
        }
    }
    private void WriteState(BinaryWriter writer,object value,Dictionary<object,int> seen,bool root) {
        if(value==null) {writer.Write("null");return;}
        Type t=value.GetType();writer.Write(t.FullName??t.Name);
        if(Atomic(t)) {
            if(value is double) writer.Write(BitConverter.DoubleToInt64Bits((double)value));
            else if(value is float) writer.Write(BitConverter.GetBytes((float)value));
            else writer.Write(Convert.ToString(value,CultureInfo.InvariantCulture)??"");
            return;
        }
        int id;
        if(!t.IsValueType && seen.TryGetValue(value,out id)) {writer.Write("ref");writer.Write(id);return;}
        string boundary=Boundary(value);
        if(boundary!=null && !(root && Object.ReferenceEquals(value,engine))) {
            writer.Write("boundary");writer.Write(boundary);
            if(value is MemberInfo) writer.Write(((MemberInfo)value).ToString());
            return;
        }
        if(!t.IsValueType) {id=seen.Count;seen.Add(value,id);writer.Write("id");writer.Write(id);}
        Delegate callback=value as Delegate;
        if(callback!=null) {
            Delegate[] list=callback.GetInvocationList();writer.Write(list.Length);
            foreach(Delegate item in list) {
                writer.Write(item.Method.Module.ModuleVersionId.ToString());writer.Write(item.Method.MetadataToken);
                WriteState(writer,item.Target,seen,false);
            }
            return;
        }
        Array array=value as Array;
        if(array!=null) {
            writer.Write(array.Rank);foreach(int length in GetLengths(array)) writer.Write(length);
            foreach(object item in array) WriteState(writer,item,seen,false);
            return;
        }
        FieldInfo[] fields=Fields(t);writer.Write(fields.Length);
        foreach(FieldInfo field in fields) {
            writer.Write(field.DeclaringType.FullName);writer.Write(field.MetadataToken);
            WriteState(writer,field.GetValue(value),seen,false);
        }
    }
    private static int[] GetLengths(Array array) {
        int[] result=new int[array.Rank];for(int i=0;i<result.Length;i++)result[i]=array.GetLength(i);return result;
    }
}
