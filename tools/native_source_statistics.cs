using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;

// Headless125C computes in machine mode. The original client later invokes
// EC1 during presentation playback to update1288/1289. Observe only the existing
// AddActionDamage presentation sink, run the unmodified receiver on an isolated
// graph, pair it with the original CB7 event, then import via original1287.
// Battle damage, HP, RNG, owner attribution and End construction remain native.
public sealed class OfflineNativeSourceStatisticsV1 {
    private sealed class EventIdentity {
        public int Kind, Actor, Target;
        public long Damage;
    }
    private readonly Module module;
    private readonly object engine, manager, collector;
    private readonly FieldInfo statsField, skip;
    private readonly MethodInfo receiver, unitEngine, teamPlay, roster, reserve, statsTotal, unitClone, stateGetter, stateSetter;
    private readonly OfflineNativeDisplayProjectionV1 fingerprint;
    private readonly List<FieldInfo> externalSlots = new List<FieldInfo>();
    private readonly List<EventIdentity> pending = new List<EventIdentity>();
    private readonly Dictionary<int,int> eventKinds = new Dictionary<int,int>();
    private object previousState;
    private bool armed, verified;
    public Func<string> ExternalStateFingerprint { get; set; }
    public int Observed { get; private set; }
    public int Ignored { get; private set; }
    public int VerifiedIsolated { get; private set; }
    public int ConfirmedEvents { get; private set; }
    public int ConfirmedRounds { get; private set; }
    public int CollectionLookupChecks { get; private set; }
    public readonly List<Dictionary<string,object>> Rounds = new List<Dictionary<string,object>>();

    public OfflineNativeSourceStatisticsV1(Module module, object engine, object manager) {
        this.module=module;this.engine=engine;this.manager=manager;
        unitEngine=(MethodInfo)module.ResolveMethod(0x06000D20);
        teamPlay=(MethodInfo)module.ResolveMethod(0x060011FA);
        roster=(MethodInfo)module.ResolveMethod(0x06000F99);
        reserve=(MethodInfo)module.ResolveMethod(0x06001258);
        receiver=(MethodInfo)module.ResolveMethod(0x06000EC1);
        statsTotal=(MethodInfo)module.ResolveMethod(0x06001282);
        unitClone=(MethodInfo)module.ResolveMethod(0x06000F13);
        stateGetter=(MethodInfo)module.ResolveMethod(0x060005F1);
        stateSetter=(MethodInfo)module.ResolveMethod(0x060005F2);
        foreach(FieldInfo field in engine.GetType().GetFields((BindingFlags)60)) {
            if(field.FieldType!=statsTotal.DeclaringType)continue;
            if(statsField!=null)throw new InvalidOperationException("Ambiguous native statistics source");
            statsField=field;
        }
        if(statsField==null)throw new InvalidOperationException("Missing native statistics source");
        collector=Activator.CreateInstance(statsTotal.DeclaringType);
        skip=manager.GetType().GetField("OfflineReceiverSkipCapture",(BindingFlags)60);
        if(skip==null)throw new InvalidOperationException("Native source-statistics observer is absent");
        fingerprint=new OfflineNativeDisplayProjectionV1(engine,manager,unitClone);
        // Only explicitly injected, already managed IO fields are inspected.
        // Do not initialize arbitrary client static constructors for auditing.
        foreach(Type type in module.Assembly.GetTypes()) {
                if(type.ContainsGenericParameters)continue;
                foreach(FieldInfo field in type.GetFields(BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static|BindingFlags.DeclaredOnly))
                    if(field.Name.StartsWith("Offline",StringComparison.Ordinal) && field.Name!="OfflineReceiverSkipCapture")externalSlots.Add(field);
        }
        foreach(Assembly assembly in AppDomain.CurrentDomain.GetAssemblies()) {
            Type random=assembly.GetType("UnityEngine.Random",false);
            if(random==null)continue;
            foreach(FieldInfo field in random.GetFields(BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static))
                if(field.Name.StartsWith("Offline",StringComparison.Ordinal))externalSlots.Add(field);
        }
        externalSlots.Sort(delegate(FieldInfo a,FieldInfo b){return String.CompareOrdinal(a.DeclaringType.FullName+"."+a.Name,b.DeclaringType.FullName+"."+b.Name);});
        manager.GetType().GetField("OfflineReceiverObserver",(BindingFlags)60).SetValue(null,new Action<object,object>(Observe));
    }
    public void Arm() {
        if(armed || pending.Count!=0)throw new InvalidOperationException("Native statistics round is already armed or unconfirmed");
        if(ExternalStateFingerprint==null)throw new InvalidOperationException("External callback-state audit is required");
        // Preserve source1284 rows initialized by original team changes.
        module.ResolveMethod(0x06001287).Invoke(collector,new object[]{module.ResolveMethod(0x0600128B).Invoke(statsField.GetValue(engine),new object[0])});
        previousState=stateGetter.Invoke(manager,new object[0]);
        // Original DoTurnStart sets START_TURN immediately before125C; this is
        // required by1266 to record original CB7 execution events. Do not set
        // it during initialization or selection, whose range rules consult it.
        stateSetter.Invoke(manager,new object[]{Enum.ToObject(stateSetter.GetParameters()[0].ParameterType,2)});
        verified=false;armed=true;
    }
    public void Disarm() {
        if(!armed)return;
        armed=false;
        stateSetter.Invoke(manager,new object[]{previousState});
        if(verified)pending.Clear();
    }
    public void VerifyRecordedRound() {
        if(!armed || verified)throw new InvalidOperationException("Native statistics round is not awaiting verification");
        IDictionary recorded=module.ResolveField(0x04000CB7).GetValue(engine) as IDictionary;
        if(recorded==null)throw new InvalidOperationException("Original CB7 events are absent");
        int count=0,heals=0;
        foreach(DictionaryEntry entry in recorded) {
            int kind=Convert.ToInt32(module.ResolveField(0x04000D72).GetValue(entry.Key));
            if(kind==8 || kind==9)heals++;
            if(kind!=1 && kind!=4 && kind!=6 && kind!=7)continue;
            if(count>=pending.Count)throw new InvalidOperationException("Original damage event lacks a source receiver");
            EventIdentity row=pending[count];
            if(kind!=row.Kind || Convert.ToInt64(module.ResolveField(0x04000D80).GetValue(entry.Value))!=row.Damage ||
                Convert.ToInt32(module.ResolveField(0x04000D73).GetValue(entry.Key))!=row.Actor ||
                Convert.ToInt32(module.ResolveField(0x04000D74).GetValue(entry.Key))!=row.Target)
                throw new InvalidOperationException("Original event identity differs from isolated source receiver");
            int previous;eventKinds.TryGetValue(kind,out previous);eventKinds[kind]=previous+1;count++;
        }
        if(count!=pending.Count)throw new InvalidOperationException("Source receiver lacks original damage-event confirmation");
        // No statistics become authoritative until every receiver is paired.
        module.ResolveMethod(0x06001287).Invoke(statsField.GetValue(engine),new object[]{Statistics});
        ConfirmedEvents+=count;ConfirmedRounds++;verified=true;
        if(Rounds.Count>=2000)throw new InvalidOperationException("Native statistics round audit limit exceeded");
        Rounds.Add(new Dictionary<string,object>{{"events",recorded.Count},{"damage_events",count},{"receiver_entries",pending.Count},
            {"healing_events",heals},{"exact_source_event_pairing",true},{"source_total",Total}});
    }
    public long Total { get { return (long)statsTotal.Invoke(collector,new object[0]); } }
    public object Statistics { get { return module.ResolveMethod(0x0600128B).Invoke(collector,new object[0]); } }
    public Dictionary<string,object> Proof {
        get {
            return new Dictionary<string,object>{{"schema",1},{"contract","original_EC1_isolated_CB7_confirmed_1287_v1"},
                {"rounds",ConfirmedRounds},{"damage_events",ConfirmedEvents},{"isolated_receivers",VerifiedIsolated},
                {"ignored_receivers",Ignored},{"collection_lookup_checks",CollectionLookupChecks},{"source_total",Total},
                {"event_kinds",EventKindProof()},{"external_slots",externalSlots.Count},
                {"authoritative_state_unchanged",true},{"external_state_unchanged",true}};
        }
    }
    private Dictionary<string,int> EventKindProof() {
        var proof=new Dictionary<string,int>();
        foreach(KeyValuePair<int,int> row in eventKinds)proof.Add(row.Key.ToString(),row.Value);
        return proof;
    }
    private bool IsAuthoritativeTarget(object target) {
        if(!Object.ReferenceEquals(engine,unitEngine.Invoke(target,new object[0])))return false;
        Type teamType=teamPlay.GetParameters()[0].ParameterType;
        foreach(int team in new int[]{1,2}) {
            object play=teamPlay.Invoke(engine,new object[]{Enum.ToObject(teamType,team)});
            foreach(object unit in (IEnumerable)roster.Invoke(play,new object[0]))
                if(Object.ReferenceEquals(unit,target))return true;
        }
        return false;
    }
    private string ExternalSnapshot() {
        var values=new Dictionary<string,object>();
        foreach(FieldInfo field in externalSlots) {
            object value=field.GetValue(null);
            string key=field.DeclaringType.FullName+"."+field.Name;
            if(value!=null && !value.GetType().IsValueType && !(value is string))
                values.Add("identity:"+key,RuntimeHelpers.GetHashCode(value));
            // A delegate's implementation belongs to the host. Audit its
            // identity here and its mutable closure state through the required
            // ExternalStateFingerprint callback (entropy/death/log counts).
            if(value is Delegate)value="delegate:"+RuntimeHelpers.GetHashCode(value).ToString();
            values.Add(key,value);
        }
        values.Add("external_callback_state",ExternalStateFingerprint());
        return fingerprint.Fingerprint(values);
    }
    public void Observe(object target,object payload) {
        if(!armed || (bool)skip.GetValue(null))return;
        if(!IsAuthoritativeTarget(target)){Ignored++;return;}
        if(module.ResolveMethod(0x06000E04).Invoke(target,new object[0])!=null)
            throw new InvalidOperationException("Headless source receiver unexpectedly owns Unity presentation");
        if(pending.Count>=10000)throw new InvalidOperationException("Native statistics event audit limit exceeded");
        Observed++;
        string before=fingerprint.Fingerprint(engine),external=ExternalSnapshot();
        var copier=new OfflineNativeDisplayProjectionV1(null,manager,unitClone);
        object copyEngine=copier.Clone(engine),copyTarget=copier.Clone(target),copyPayload=copier.Clone(payload);
        if(Object.ReferenceEquals(engine,copyEngine) || Object.ReferenceEquals(target,copyTarget) ||
            !Object.ReferenceEquals(copyEngine,unitEngine.Invoke(copyTarget,new object[0])) || !copier.AllMutableCopiesAreIndependent())
            throw new InvalidOperationException("Source receiver graph is not isolated");
        CollectionLookupChecks+=copier.VerifyClonedCollectionLookups();
        statsField.SetValue(copyEngine,collector);
        reserve.Invoke(copyEngine,new object[]{true});
        try {skip.SetValue(null,true);receiver.Invoke(copyTarget,new object[]{copyPayload});}
        finally {skip.SetValue(null,false);}
        if(before!=fingerprint.Fingerprint(engine) || external!=ExternalSnapshot())
            throw new InvalidOperationException("Isolated source receiver changed authoritative or external state");
        VerifiedIsolated++;
        object actor=module.ResolveField(0x040009AB).GetValue(payload),descriptor=module.ResolveField(0x040009AE).GetValue(payload);
        pending.Add(new EventIdentity{Damage=Convert.ToInt64(module.ResolveField(0x040009A7).GetValue(payload)),
            Actor=actor==null?0:Convert.ToInt32(module.ResolveMethod(0x06000D22).Invoke(actor,new object[0])),
            Target=Convert.ToInt32(module.ResolveMethod(0x06000D22).Invoke(target,new object[0])),
            Kind=Convert.ToInt32(module.ResolveField(0x040009A0).GetValue(descriptor))});
    }
}
