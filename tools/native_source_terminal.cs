using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;

// The visual client applies both red end-turn passes before its source result
// guard skips blue healing. A machine-only125C run can finish that healing
// before its final result check. Keep the machine and End packet untouched;
// prove the earlier visual boundary on a complete independent managed graph.
// No HP, damage, result constant, seed or server reply is used as a correction.
public sealed class OfflineNativeSourceTerminalV1 {
    public const string Contract="original_11EF_red_complete_isolated_AB9_v1";
    private const BindingFlags Flags=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance|BindingFlags.Static;
    private readonly Module module;
    private readonly object engine, manager;
    private readonly MethodInfo getPlay, getRoster, getTurn, getResult, getUnitEngine, externalSnapshot;
    private readonly object statistics;
    private readonly FieldInfo singleton;
    private readonly Type teamType;
    private readonly object red, blue;
    private bool armed;
    public Dictionary<string,object> Witness { get; private set; }

    public OfflineNativeSourceTerminalV1(Module module,object engine,object manager) {
        this.module=module;this.engine=engine;this.manager=manager;
        getPlay=(MethodInfo)module.ResolveMethod(0x060011FA);
        getRoster=(MethodInfo)module.ResolveMethod(0x06000F99);
        getTurn=(MethodInfo)module.ResolveMethod(0x0600119C);
        getResult=(MethodInfo)module.ResolveMethod(0x06000CB4);
        getUnitEngine=(MethodInfo)module.ResolveMethod(0x06000D20);
        teamType=getPlay.GetParameters()[0].ParameterType;
        red=Enum.Parse(teamType,"TT_RED");blue=Enum.Parse(teamType,"TT_BLUE");
        singleton=manager.GetType().GetField("OfflineInstance",Flags);
        if(singleton==null || !Object.ReferenceEquals(singleton.GetValue(null),manager))
            throw new InvalidOperationException("Source terminal manager singleton is not the audited headless boundary");
        Delegate sourceObserver=(Delegate)manager.GetType().GetField("OfflineReceiverObserver",Flags).GetValue(null);
        statistics=sourceObserver==null?null:sourceObserver.Target;
        externalSnapshot=statistics==null?null:statistics.GetType().GetMethod("ExternalSnapshot",BindingFlags.Instance|BindingFlags.NonPublic);
        if(externalSnapshot==null)throw new InvalidOperationException("Source terminal external-state audit is unavailable");
        FieldInfo observer=module.ResolveMethod(0x060011EF).DeclaringType.GetField("OfflineSourceTerminalObserver",Flags);
        if(observer==null)throw new InvalidOperationException("Source red-phase observer is absent");
        observer.SetValue(null,new Action<object,int>(Observe));
    }
    public void Arm() {
        if(armed)throw new InvalidOperationException("Source terminal observation is already armed");
        Witness=null;
        // Only activity battles use this source completion boundary. Other
        // modes keep their existing settlement and verification contracts.
        armed=Convert.ToInt32(module.ResolveMethod(0x06001177).Invoke(engine,new object[0]))==17;
    }
    public void Disarm() { armed=false; }
    private object Play(object graph,object team) { return getPlay.Invoke(graph,new object[]{team}); }
    private object Roster(object graph,object team) { return getRoster.Invoke(Play(graph,team),new object[0]); }
    private int Result(object graph) { return Convert.ToInt32(getResult.Invoke(getTurn.Invoke(graph,new object[0]),new object[0])); }
    private string ExternalFingerprint() { return (string)externalSnapshot.Invoke(statistics,new object[0]); }
    private object CloneHost(object original,OfflineNativeDisplayProjectionV1 projection,object copyEngine,object copyManager,object sourceProcess,object copyProcess) {
        if(Object.ReferenceEquals(original,engine))return copyEngine;
        if(Object.ReferenceEquals(original,manager))return copyManager;
        if(Object.ReferenceEquals(original,sourceProcess))return copyProcess;
        return projection.Clone(original);
    }
    private Dictionary<string,object> Snapshot(object graph) {
        var teams=new Dictionary<string,object>();
        foreach(var spec in new[]{new object[]{"red",red},new object[]{"blue",blue}}) {
            object play=Play(graph,spec[1]);
            var units=new List<Dictionary<string,object>>();
            foreach(object unit in (IEnumerable)getRoster.Invoke(play,new object[0])) {
                int id=Convert.ToInt32(module.ResolveMethod(0x06000D28).Invoke(unit,new object[0]));
                if(id<=0)continue;
                if(!Object.ReferenceEquals(graph,getUnitEngine.Invoke(unit,new object[0])))
                    throw new InvalidOperationException("Source terminal unit escaped its isolated engine");
                units.Add(new Dictionary<string,object>{{"char",id},
                    {"unique_index",module.ResolveMethod(0x06000D22).Invoke(unit,new object[0])},
                    {"inventory",module.ResolveMethod(0x06000D24).Invoke(unit,new object[0])},
                    {"position",module.ResolveMethod(0x06000D2A).Invoke(unit,new object[0])},
                    {"hp",module.ResolveMethod(0x06000E52).Invoke(unit,new object[0])},
                    {"costume",module.ResolveMethod(0x06000DF4).Invoke(unit,new object[0])},
                    {"current",module.ResolveMethod(0x06000D73).Invoke(unit,new object[0])}});
            }
            teams.Add((string)spec[0],new Dictionary<string,object>{{"units",units},{"sp",module.ResolveMethod(0x06000F8D).Invoke(play,new object[0])}});
        }
        return new Dictionary<string,object>{{"turn",module.ResolveMethod(0x06001183).Invoke(graph,new object[0])},
            {"result",Result(graph)},{"teams",teams}};
    }
    public void Observe(object observedEngine,int excludedTeam) {
        // TT_BLUE skips both red passes at the original branch. TT_RED is a
        // different partial path. Only the actual TT_NONE end-turn is valid.
        if(!armed || excludedTeam!=0 || !Object.ReferenceEquals(observedEngine,engine))return;
        if(Result(engine)!=0)return;
        // Reuse the source liveness predicate, including resurrection queues,
        // pending deaths and summon flags; do not infer death from HP alone.
        MethodBase alive=module.ResolveMethod(0x06001085);
        bool redAlive=(bool)alive.Invoke(null,new object[]{Roster(engine,red),false});
        bool blueAlive=(bool)alive.Invoke(null,new object[]{Roster(engine,blue),false});
        if(redAlive && blueAlive)return;
        if(Witness!=null)throw new InvalidOperationException("Multiple source terminal witnesses in one round");
        var projection=new OfflineNativeDisplayProjectionV1(null,manager,(MethodInfo)module.ResolveMethod(0x06000F13));
        string before=projection.Fingerprint(engine),externalBefore=ExternalFingerprint();
        object copyEngine=projection.Clone(engine);
        object sourceProcess=manager.GetType().GetField("_battleProcessManager",Flags).GetValue(manager);
        MethodInfo memberwise=typeof(object).GetMethod("MemberwiseClone",BindingFlags.Instance|BindingFlags.NonPublic);
        object copyManager=memberwise.Invoke(manager,new object[0]);
        object copyProcess=memberwise.Invoke(sourceProcess,new object[0]);
        // Unity constructs these two host objects. Independently copy every
        // managed field, then connect their current display grids to the same
        // isolated complete graph. No native Unity construction is invoked.
        foreach(var pair in new[]{new object[]{manager,copyManager},new object[]{sourceProcess,copyProcess}}) {
            for(Type type=pair[0].GetType();type!=null;type=type.BaseType) {
                foreach(FieldInfo field in type.GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly)) {
                    object original=field.GetValue(pair[0]);
                    object copied=CloneHost(original,projection,copyEngine,copyManager,sourceProcess,copyProcess);
                    if(!Object.ReferenceEquals(original,copied))field.SetValue(pair[1],copied);
                }
            }
        }
        module.ResolveField(0x04000546).SetValue(copyManager,copyEngine);
        module.ResolveField(0x04000787).SetValue(copyProcess,Roster(copyEngine,red));
        module.ResolveField(0x04000788).SetValue(copyProcess,Roster(copyEngine,blue));
        module.ResolveField(0x04000789).SetValue(copyProcess,getTurn.Invoke(copyEngine,new object[0]));
        module.ResolveField(0x04000571).SetValue(copyManager,Play(copyEngine,red));
        module.ResolveField(0x04000572).SetValue(copyManager,Play(copyEngine,blue));
        bool terminal;
        try {
            // A87 consults the manager singleton even when called on a cloned
            // process. Temporarily bind the independent source host as well;
            // restoring this boundary is mandatory on every outcome.
            singleton.SetValue(null,copyManager);
            terminal=(bool)module.ResolveMethod(0x06000AB9).Invoke(copyProcess,new object[]{false});
        } finally { singleton.SetValue(null,manager); }
        if(before!=projection.Fingerprint(engine))throw new InvalidOperationException("Source terminal check changed the authoritative engine or RNG");
        if(externalBefore!=ExternalFingerprint())throw new InvalidOperationException("Source terminal check changed external state or RNG");
        if(!projection.AllMutableCopiesAreIndependent() || Object.ReferenceEquals(manager,copyManager) || Object.ReferenceEquals(sourceProcess,copyProcess))
            throw new InvalidOperationException("Source terminal graph is not independent");
        int lookupChecks=projection.VerifyClonedCollectionLookups();
        int result=Result(copyEngine);
        if(!terminal)return;
        if(result!=1 && result!=2)throw new InvalidOperationException("Unexpected original event terminal result");
        Dictionary<string,object> snapshot=Snapshot(copyEngine);
        Witness=new Dictionary<string,object>{{"schema",1},{"contract",Contract},{"turn",snapshot["turn"]},{"result",result},
            {"snapshot",snapshot},{"source_mode",17},{"observer","0x060011EF@0x0034"},{"source_check","0x06000AB9 unchanged"},
            {"authoritative_state_unchanged",true},{"external_state_unchanged",true},{"isolated_source_check",true},
            {"cloned_mutable_objects",projection.ClonedObjects},{"cloned_collection_lookup_checks",lookupChecks}};
    }
}
