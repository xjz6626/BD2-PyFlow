using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Collections.Generic;
using dnlib.DotNet;
using dnlib.DotNet.Emit;

public static class NativeClientStructureExport {
    static ModuleDefMD current;
    static bool Named(string s) { return s.All(c => c < 128); }
    static string Name(string s) { return Named(s) ? s : "?"; }
    static string B(string s) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(s ?? "")); }
    static string T(ITypeDefOrRef t) {
        if(t == null) return "null";
        TypeSpec spec=t as TypeSpec;
        if(spec != null) return S(spec.TypeSig);
        TypeDef d=t as TypeDef;
        if(d == null && t.DefinitionAssembly != null && t.DefinitionAssembly.Name == current.Assembly.Name) {
            try { d=t.ResolveTypeDef(); } catch { }
        }
        if(d != null && d.Module == current) {
            if(Named(d.FullName)) return d.FullName;
            return "internal:"+(d.IsEnum?"enum":d.IsValueType?"value":d.IsInterface?"interface":"class")+":"+d.GenericParameters.Count;
        }
        return t.FullName;
    }
    static string S(TypeSig s) {
        if(s == null)return "null";
        GenericInstSig g=s as GenericInstSig;
        if(g != null)return S(g.GenericType)+"<"+String.Join(",",g.GenericArguments.Select(S))+">";
        TypeDefOrRefSig r=s as TypeDefOrRefSig;
        if(r != null)return T(r.TypeDefOrRef);
        if(s.Next != null)return s.ElementType+"("+S(s.Next)+")";
        return s.FullName;
    }
    static string MS(IMethod m) {
        if(m == null)return "null";
        MethodSpec spec=m as MethodSpec;
        if(spec != null)return MS(spec.Method)+"<"+String.Join(",",spec.GenericInstMethodSig.GenericArguments.Select(S))+">";
        MethodSig s=m.MethodSig;
        return T(m.DeclaringType)+"::"+Name(m.Name)+"|"+(s==null?"null":s.HasThis+":"+s.GenParamCount+":"+S(s.RetType)+"("+String.Join(",",s.Params.Select(S))+")");
    }
    static string FS(IField f) { return T(f.DeclaringType)+"::"+Name(f.Name)+":"+S(f.FieldSig.Type); }
    static string Token(object value) {
        MethodDef m=value as MethodDef;
        if(m!=null && m.Module==current)return m.MDToken.Raw.ToString("X8");
        FieldDef f=value as FieldDef;
        if(f!=null && f.Module==current)return f.MDToken.Raw.ToString("X8");
        TypeDef t=value as TypeDef;
        if(t!=null && t.Module==current)return t.MDToken.Raw.ToString("X8");
        MethodSpec sp=value as MethodSpec;
        if(sp!=null)return Token(sp.Method);
        MemberRef mr=value as MemberRef;
        if(mr!=null) {
            try { if(mr.IsMethodRef)return Token(mr.ResolveMethod()); if(mr.IsFieldRef)return Token(mr.ResolveField()); } catch { }
        }
        TypeRef tr=value as TypeRef;
        if(tr!=null) { try{return Token(tr.ResolveTypeDef());}catch{} }
        TypeSpec ts=value as TypeSpec;
        if(ts!=null) {
            GenericInstSig gi=ts.TypeSig as GenericInstSig;
            if(gi!=null)return Token(gi.GenericType.TypeDefOrRef);
            TypeDefOrRefSig dr=ts.TypeSig as TypeDefOrRefSig;
            if(dr!=null)return Token(dr.TypeDefOrRef);
        }
        return "";
    }
    public static void Run(string path,string output) {
        current=ModuleDefMD.Load(path);
        using(var w=new StreamWriter(output,false,new UTF8Encoding(false))) {
          foreach(TypeDef t in current.GetTypes()) {
            string typeShape=T(t)+"|base="+T(t.BaseType)+"|g="+t.GenericParameters.Count+"|interfaces="+String.Join(",",t.Interfaces.Select(x=>T(x.Interface)).OrderBy(x=>x));
            string members=String.Join(";",t.Fields.Select(x=>(x.IsStatic?"s":"i")+S(x.FieldSig.Type)).OrderBy(x=>x))+"|"+String.Join(";",t.Methods.Select(MS).OrderBy(x=>x));
            w.WriteLine("T\t"+t.MDToken.Raw.ToString("X8")+"\t"+(t.DeclaringType==null?"":t.DeclaringType.MDToken.Raw.ToString("X8"))+"\t"+B(t.Name)+"\t"+B(t.FullName)+"\t"+B(typeShape)+"\t"+B(members)+"\t");
            foreach(FieldDef f in t.Fields) {
              string fs=FS(f)+"|"+f.Attributes+"|"+(f.HasConstant?Convert.ToString(f.Constant.Value,System.Globalization.CultureInfo.InvariantCulture):"");
              w.WriteLine("F\t"+f.MDToken.Raw.ToString("X8")+"\t"+t.MDToken.Raw.ToString("X8")+"\t"+B(f.Name)+"\t"+B(f.FullName)+"\t"+B(fs)+"\t\t");
            }
            foreach(MethodDef m in t.Methods) {
              string sig=MS(m)+"|"+m.Attributes;
              var code=new StringBuilder();var edges=new List<string>();
              if(m.HasBody) {
                var ins=m.Body.Instructions;
                for(int i=0;i<ins.Count;i++) {
                  Instruction x=ins[i];object o=x.Operand;
                  code.Append(x.OpCode.Code).Append(':');
                  IMethod mm=o as IMethod;IField ff=o as IField;ITypeDefOrRef tt=o as ITypeDefOrRef;
                  if(mm!=null)code.Append(MS(mm));
                  else if(ff!=null)code.Append(FS(ff));
                  else if(tt!=null)code.Append(T(tt));
                  else if(o is Instruction)code.Append("branch:").Append(ins.IndexOf((Instruction)o));
                  else if(o is IList<Instruction>)code.Append("switch:").Append(String.Join(",",((IList<Instruction>)o).Select(z=>ins.IndexOf(z))));
                  else if(o is Local)code.Append("local:").Append(((Local)o).Index).Append(':').Append(S(((Local)o).Type));
                  else if(o is Parameter)code.Append("arg:").Append(((Parameter)o).Index);
                  else if(o is string)code.Append("str:").Append(Convert.ToBase64String(Encoding.UTF8.GetBytes((string)o)));
                  else if(o!=null)code.Append(Convert.ToString(o,System.Globalization.CultureInfo.InvariantCulture));
                  code.Append(';');
                  string tok=Token(o);if(tok!="")edges.Add(i+":"+tok);
                }
                code.Append("|locals=").Append(String.Join(",",m.Body.Variables.Select(z=>S(z.Type))));
                foreach(var eh in m.Body.ExceptionHandlers)code.Append("|eh:").Append(eh.HandlerType).Append(':').Append(T(eh.CatchType)).Append(':').Append(ins.IndexOf(eh.TryStart)).Append(':').Append(ins.IndexOf(eh.TryEnd)).Append(':').Append(ins.IndexOf(eh.HandlerStart)).Append(':').Append(ins.IndexOf(eh.HandlerEnd));
              }
              w.WriteLine("M\t"+m.MDToken.Raw.ToString("X8")+"\t"+t.MDToken.Raw.ToString("X8")+"\t"+B(m.Name)+"\t"+B(m.FullName)+"\t"+B(sig)+"\t"+B(code.ToString())+"\t"+String.Join(",",edges));
            }
          }
        }
        current.Dispose();current=null;
    }
}
