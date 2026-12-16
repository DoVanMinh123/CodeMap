using System.Collections.Concurrent;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace CodeMap;

/// <param name="Parts">Every file declaring a partial type (null when declared once).</param>
/// <param name="EndLine">Last line (1-based) of the declaration in <paramref name="File"/>, body included.</param>
/// <param name="SigLine">First line of the header (modifiers, type, name), after attributes and comments.</param>
/// <param name="SigEnd">Last line of the header: name, type parameters, parameter list, base list.</param>
/// <param name="Accessors">A property / indexer / event with accessors: [get first, get last, set first, set last] lines
/// (add / remove for an event; 0 = none). An expression body (<c>int X =&gt; a;</c>) is a getter.</param>
/// <param name="PartRanges">A partial type: every declaration of it (file, first / last line, header lines).</param>
sealed record Node(string Id, string Kind, string Name, string? Container, string Assembly, string File, int Line, int EndLine,
                   int SigLine, int SigEnd, string[] Flags, string[]? Parts = null, int[]? Accessors = null,
                   PartRange[]? PartRanges = null);

sealed record PartRange(string File, int Line, int EndLine, int SigLine, int SigEnd);

/// <summary>Every use behind one edge (src, dst, kind): its lines, the objects it runs on, read / write.</summary>
sealed class EdgeInfo
{
    /// <summary>Lines (1-based) of the uses in the source member's file; empty = a declaration-level relation.</summary>
    public SortedSet<int> Lines { get; } = new();
    /// <summary>Object each use runs on (instance members of classes / interfaces): "s" = this (implicit or
    /// <c>this.</c>), "b" = <c>base.</c>, a type id = the static type of the receiver expression (a project type),
    /// "tm&lt;n&gt;" / "tc&lt;n&gt;" = type parameter n of the generic method / type, "?" = unknown (outside the project).
    /// Calls to a generic method of the project also hold "g:" + its type arguments ("," between; same codes).</summary>
    public SortedSet<string> Recv { get; } = new(StringComparer.Ordinal);
    /// <summary><c>uses</c>: 1 = read, 2 = write, 3 = both (++, +=, ref).</summary>
    public int Access;
    public int Line => Lines.Count > 0 ? Lines.Min : 0;

    public void Add(int line, string? recv, int access)
    {
        lock (this)
        {
            if (line > 0) Lines.Add(line);
            if (recv != null) Recv.Add(recv);
            Access |= access;
        }
    }
}

/// <summary>Walks every user source file and records declarations (nodes) and semantic relations (edges).</summary>
sealed class GraphBuilder
{
    static readonly HashSet<string> UnityMessages = new(StringComparer.Ordinal)
    {
        "Awake", "Start", "Update", "FixedUpdate", "LateUpdate", "OnEnable", "OnDisable", "OnDestroy", "Reset", "OnValidate",
        "OnApplicationPause", "OnApplicationFocus", "OnApplicationQuit", "OnGUI", "OnDrawGizmos", "OnDrawGizmosSelected",
        "OnBecameVisible", "OnBecameInvisible", "OnTransformParentChanged", "OnTransformChildrenChanged", "OnRectTransformDimensionsChange",
        "OnCollisionEnter", "OnCollisionExit", "OnCollisionStay", "OnCollisionEnter2D", "OnCollisionExit2D", "OnCollisionStay2D",
        "OnTriggerEnter", "OnTriggerExit", "OnTriggerStay", "OnTriggerEnter2D", "OnTriggerExit2D", "OnTriggerStay2D",
        "OnMouseDown", "OnMouseUp", "OnMouseEnter", "OnMouseExit", "OnMouseOver", "OnMouseDrag", "OnMouseUpAsButton",
        "OnAnimatorMove", "OnAnimatorIK", "OnParticleCollision", "OnParticleSystemStopped", "OnRenderObject", "OnWillRenderObject",
        "OnPreRender", "OnPostRender", "OnRenderImage", "OnPreCull", "OnAudioFilterRead", "OnControllerColliderHit", "OnJointBreak",
        "OnCanvasGroupChanged", "OnDidApplyAnimationProperties", "OnBeforeTransformParentChanged",
        "OnStateEnter", "OnStateExit", "OnStateUpdate", "OnStateMove", "OnStateIK", "OnStateMachineEnter", "OnStateMachineExit",
        "OnPointerClick", "OnPointerDown", "OnPointerUp", "OnPointerEnter", "OnPointerExit", "OnBeginDrag", "OnDrag", "OnEndDrag", "OnDrop", "OnScroll",
        "CreateGUI", "OnInspectorGUI", "OnSceneGUI", "OnPostprocessAllAssets", "OnPreprocessBuild", "OnPostprocessBuild",
    };
    static readonly string[] UnityBases =
    {
        "UnityEngine.MonoBehaviour", "UnityEngine.ScriptableObject", "UnityEngine.StateMachineBehaviour",
        "UnityEditor.Editor", "UnityEditor.EditorWindow", "UnityEngine.EventSystems.UIBehaviour",
    };
    static readonly HashSet<string> EntryAttributes = new(StringComparer.Ordinal)
    {
        "RuntimeInitializeOnLoadMethodAttribute", "InitializeOnLoadMethodAttribute", "InitializeOnLoadAttribute",
        "MenuItemAttribute", "ContextMenuAttribute", "DidReloadScriptsAttribute", "PostProcessBuildAttribute", "PostProcessSceneAttribute",
    };
    /// <summary>NUnit / Unity Test Framework test methods (flag <c>test</c>): the Test Runner calls them.</summary>
    static readonly HashSet<string> TestAttributes = new(StringComparer.Ordinal)
    {
        "TestAttribute", "TestCaseAttribute", "TestCaseSourceAttribute", "UnityTestAttribute", "TheoryAttribute",
    };

    readonly UnityCompilations _u;
    readonly string _root;
    public ConcurrentDictionary<string, Node> Nodes { get; } = new();
    readonly Dictionary<string, int> NodeRank = new(StringComparer.Ordinal);   // under lock (Nodes): 1 = no body
    /// <summary>Edge → its uses (lines in the source member's file, receivers, read / write).</summary>
    public ConcurrentDictionary<(string Src, string Dst, string Kind), EdgeInfo> Edges { get; } = new();
    public long Unresolved;      // invocations Roslyn could not bind
    public long ExternalTargets; // edges whose target is outside user source (Unity API, packages) — dropped
    public ConcurrentDictionary<string, int> CompileErrors { get; } = new();

    public GraphBuilder(UnityCompilations u, string root) { _u = u; _root = root; }

    /// <summary>Per assembly: counters kept in code.json so a later build can reuse the assembly without walking it.</summary>
    public sealed class AsmStats
    {
        public long Unresolved, External, Dynamic;
        public int Errors;
        public Dictionary<string, int> Variants { get; } = new();
        /// <summary>Reused assembly: the assemblies it shared node ids with in the previous map (kept as they were).</summary>
        public List<string> OldShares { get; } = new();
    }
    public Dictionary<string, AsmStats> PerAssembly { get; } = new(StringComparer.Ordinal);
    /// <summary>Assemblies whose nodes / edges / string calls were loaded from the previous map (not walked).</summary>
    public HashSet<string> Reused { get; } = new(StringComparer.Ordinal);
    AsmStats Stats(string asm) => PerAssembly.TryGetValue(asm, out var s) ? s : PerAssembly[asm] = new AsmStats();
    /// <summary>Node id → every assembly declaring it. Two assemblies declaring the same id (a class of the same name
    /// in an Editor and a runtime assembly) share nodes and edges: they are reused or walked again together.</summary>
    public ConcurrentDictionary<string, ConcurrentDictionary<string, byte>> DeclaredIn { get; } = new(StringComparer.Ordinal);

    /// <summary><c>handles</c> edges start at the handler, which may sit in another assembly than the <c>+=</c> /
    /// AddListener line that made the edge: (src, dst) → the assemblies whose code made it, so a reused assembly
    /// keeps only the handles edges its own code makes.</summary>
    public ConcurrentDictionary<(string Src, string Dst), ConcurrentDictionary<string, byte>> HandlesOrigin { get; } = new();
    readonly ThreadLocal<string> _walking = new(() => "");

    /// <summary>Assembly → the other assemblies it shares node ids with.</summary>
    public Dictionary<string, SortedSet<string>> Shares()
    {
        var out_ = new Dictionary<string, SortedSet<string>>(StringComparer.Ordinal);
        foreach (var (_, set) in DeclaredIn)
        {
            if (set.Count < 2) continue;
            foreach (var a in set.Keys)
                foreach (var b in set.Keys)
                    if (a != b) (out_.TryGetValue(a, out var s) ? s : out_[a] = new SortedSet<string>(StringComparer.Ordinal)).Add(b);
        }
        return out_;
    }

    readonly ThreadLocal<bool> _countUnresolved = new(() => true); // player variants re-walk files: count once
    /// <summary>Edges dropped at the end because one side has no node (e.g. record parameters), by kind.</summary>
    public Dictionary<string, int> DroppedNoNode { get; } = new();

    string Rel(string path) => Path.GetRelativePath(_root, path).Replace('\\', '/');

    bool InSource(ISymbol s) =>
        s.Locations.Any(l => l.IsInSource && l.SourceTree is { } t && _u.IsUserSource(t.FilePath));

    static ISymbol Normalize(ISymbol s)
    {
        // A local function (or lambda) belongs to the member that declares it: calls from its body are
        // already attributed to that member, so a call into it becomes a self-edge and is skipped.
        while (s is IMethodSymbol { MethodKind: MethodKind.LocalFunction or MethodKind.AnonymousFunction } lf && lf.ContainingSymbol != null)
            s = lf.ContainingSymbol;
        if (s is IMethodSymbol { IsImplicitlyDeclared: true, MethodKind: MethodKind.Constructor or MethodKind.StaticConstructor } ic)
            return ic.ContainingType.OriginalDefinition;               // `new X()` with no ctor written
        if (s is IMethodSymbol m)
        {
            if (m.ReducedFrom != null) m = m.ReducedFrom;                       // extension method call
            if (m.PartialDefinitionPart != null) m = m.PartialDefinitionPart;   // partial method
            if (m.AssociatedSymbol is IPropertySymbol or IEventSymbol) return m.AssociatedSymbol.OriginalDefinition;
            return m.OriginalDefinition;
        }
        return s.OriginalDefinition;
    }

    static string IdOf(ISymbol s) => s.GetDocumentationCommentId() ?? s.ToDisplayString();

    static bool DerivesFromAny(INamedTypeSymbol t, out string? which)
    {
        for (var b = t.BaseType; b != null; b = b.BaseType)
        {
            var name = b.ToDisplayString();
            foreach (var u in UnityBases) if (name == u) { which = u; return true; }
        }
        which = null;
        return false;
    }

    public void Run(Action<string> log)
    {
        foreach (var (_, comp) in _u.ByFile)
        {
            var t0 = DateTime.UtcNow;
            var asm = comp.AssemblyName!;
            if (Reused.Contains(asm))
            {
                var old = Stats(asm);
                if (old.Errors > 0) CompileErrors[asm] = old.Errors;
                Interlocked.Add(ref Unresolved, old.Unresolved);
                Interlocked.Add(ref ExternalTargets, old.External);
                Interlocked.Add(ref StringCallsDynamic, old.Dynamic);
                foreach (var (label, n) in old.Variants) VariantEdges[label] = VariantEdges.GetValueOrDefault(label) + n;
                log($"  index {asm}: không đổi → dùng lại bản đồ trước");
                continue;
            }
            var (u0, e0, d0) = (Interlocked.Read(ref Unresolved), Interlocked.Read(ref ExternalTargets), Interlocked.Read(ref StringCallsDynamic));
            var trees = comp.SyntaxTrees.Where(t => _u.IsUserSource(t.FilePath)).ToList();
            Parallel.ForEach(trees, tree => Walk(comp, tree));
            var errors = comp.GetDiagnostics().Count(d => d.Severity == DiagnosticSeverity.Error);
            if (errors > 0) CompileErrors[asm] = errors;
            var st = Stats(asm);
            (st.Unresolved, st.External, st.Dynamic, st.Errors) =
                (Interlocked.Read(ref Unresolved) - u0, Interlocked.Read(ref ExternalTargets) - e0, Interlocked.Read(ref StringCallsDynamic) - d0, errors);
            log($"  index {asm}: {trees.Count} file, {(DateTime.UtcNow - t0).TotalSeconds:F1}s, lỗi compile {errors}");
        }

        // Player variants: only files with platform #if; adds what the Editor build hides.
        foreach (var v in _u.Variants)
        {
            if (Reused.Contains(v.Compilation.AssemblyName!)) continue;
            var t0 = DateTime.UtcNow;
            var e0 = Interlocked.Read(ref ExternalTargets);
            var before = Edges.Count;
            var trees = v.Compilation.SyntaxTrees.Where(t => v.FilesToWalk.Contains(t.FilePath) && _u.IsUserSource(t.FilePath)).ToList();
            Parallel.ForEach(trees, tree => Walk(v.Compilation, tree, countUnresolved: false));
            var added = Edges.Count - before;
            VariantEdges[v.Label] = VariantEdges.GetValueOrDefault(v.Label) + added;
            var vs = Stats(v.Compilation.AssemblyName!);
            vs.Variants[v.Label] = vs.Variants.GetValueOrDefault(v.Label) + added;
            vs.External += Interlocked.Read(ref ExternalTargets) - e0;
            log($"  index {v.Compilation.AssemblyName} [{v.Label}]: {trees.Count} file có #if nền tảng, +{added} cạnh, {(DateTime.UtcNow - t0).TotalSeconds:F1}s");
        }

        // Every edge must point at a node the map lists; anything else (synthesized members such as
        // record parameters) is dropped and counted so the gap stays visible.
        foreach (var e in Edges.Keys)
            if (!Nodes.ContainsKey(e.Src) || !Nodes.ContainsKey(e.Dst))
            {
                Edges.TryRemove(e, out _);
                DroppedNoNode[e.Kind] = DroppedNoNode.GetValueOrDefault(e.Kind) + 1;
            }
    }

    /// <summary>Edges found only in a player variant (code under #if UNITY_IOS, !UNITY_EDITOR, ...).</summary>
    public ConcurrentDictionary<string, int> VariantEdges { get; } = new();

    /// <summary>Unity APIs that find a method or asset by a string. Resolved later by unity_wiring.py
    /// (it has every member, base class and asset path): (owner member, API, string, receiver type or "") → first line.</summary>
    public ConcurrentDictionary<(string Owner, string Api, string Value, string Receiver), int> StringCalls { get; } = new();
    public long StringCallsDynamic; // same APIs with a string built at run time (not a constant): not resolvable

    static readonly Dictionary<string, string> StringCallApis = new(StringComparer.Ordinal)
    {
        // method name -> declaring Unity type
        ["Invoke"] = "UnityEngine.MonoBehaviour", ["InvokeRepeating"] = "UnityEngine.MonoBehaviour",
        ["CancelInvoke"] = "UnityEngine.MonoBehaviour", ["IsInvoking"] = "UnityEngine.MonoBehaviour",
        ["StartCoroutine"] = "UnityEngine.MonoBehaviour", ["StopCoroutine"] = "UnityEngine.MonoBehaviour",
        ["SendMessage"] = "*", ["SendMessageUpwards"] = "*", ["BroadcastMessage"] = "*",
        ["Load"] = "UnityEngine.Resources", ["LoadAsync"] = "UnityEngine.Resources",
    };

    /// <summary>Invoke("M") / StartCoroutine("M") / SendMessage("M") / Resources.Load("a/b") with a string first argument.</summary>
    void StringCall(SemanticModel model, ISymbol owner, InvocationExpressionSyntax inv, IMethodSymbol m)
    {
        if (!StringCallApis.TryGetValue(m.Name, out var decl) || inv.ArgumentList.Arguments.Count == 0) return;
        var ct = m.ContainingType?.ToDisplayString();
        if (decl == "*" ? ct is not ("UnityEngine.Component" or "UnityEngine.GameObject") : ct != decl) return;
        if (m.Parameters.Length == 0 || m.Parameters[0].Type.SpecialType != SpecialType.System_String) return;
        var arg = inv.ArgumentList.Arguments[0].Expression;
        if (model.GetConstantValue(arg) is not { HasValue: true, Value: string value } || value.Length == 0)
        {
            if (_countUnresolved.Value) Interlocked.Increment(ref StringCallsDynamic);
            return;
        }
        var receiver = "";
        if (decl == "UnityEngine.MonoBehaviour")
        {
            // x.Invoke("M") looks on x's type; Invoke("M") / this.Invoke("M") / base.Invoke("M") on the caller's class.
            ITypeSymbol? t = inv.Expression is MemberAccessExpressionSyntax { Expression: not (ThisExpressionSyntax or BaseExpressionSyntax) } ma
                ? model.GetTypeInfo(ma.Expression).Type
                : Normalize(owner) is INamedTypeSymbol self ? self : Normalize(owner).ContainingType;
            if (t is INamedTypeSymbol nt && InSource(nt.OriginalDefinition)) receiver = IdOf(nt.OriginalDefinition);
        }
        var api = decl == "UnityEngine.Resources" ? "Resources." + m.Name : m.Name;
        var line = inv.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        StringCalls.AddOrUpdate((IdOf(Normalize(owner)), api, value, receiver), line, (_, old) => Math.Min(old, line));
    }

    void AddEdge(ISymbol? from, ISymbol? to, string kind, SyntaxNode? site = null, string? recv = null, int access = 0,
                 string? typeArgs = null)
    {
        if (from == null || to == null) return;
        to = Normalize(to);
        if (to.ContainingType is { IsTupleType: true } or { IsAnonymousType: true }) return; // (a, b).Item1, new { X }
        if (!InSource(to)) { Interlocked.Increment(ref ExternalTargets); return; }
        var src = IdOf(Normalize(from));
        var dst = IdOf(to);
        if (src == dst && kind is not ("overrides" or "implements")) return;
        var line = site == null ? 0 : site.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
        var info = Edges.GetOrAdd((src, dst, kind), _ => new EdgeInfo());
        info.Add(line, recv, access);
        if (typeArgs != null) info.Add(0, typeArgs, 0);
        if (kind == "handles")
            HandlesOrigin.GetOrAdd((src, dst), _ => new ConcurrentDictionary<string, byte>(StringComparer.Ordinal))[_walking.Value!] = 0;
    }

    void AddNode(ISymbol s, string assembly, SyntaxNode decl)
    {
        var id = IdOf(s);
        DeclaredIn.GetOrAdd(id, _ => new ConcurrentDictionary<string, byte>(StringComparer.Ordinal))[assembly] = 0;
        var flags = new List<string>();
        if (s.DeclaredAccessibility == Accessibility.Public) flags.Add("public");
        if (s.IsStatic) flags.Add("static");
        if (s.IsAbstract && s is not INamedTypeSymbol { TypeKind: TypeKind.Interface }) flags.Add("abstract");
        // Called through a base class / interface, possibly one outside the project (PropertyDrawer.OnGUI,
        // IPointerClickHandler…): no caller in the map does not mean nobody calls it.
        if (s is IMethodSymbol or IPropertySymbol or IEventSymbol)
        {
            if (s.IsOverride) flags.Add("override");
            if (ImplementsInterface(s)) flags.Add("iface");
        }
        string kind;
        switch (s)
        {
            case INamedTypeSymbol t:
                kind = t.TypeKind switch
                {
                    TypeKind.Interface => "interface", TypeKind.Struct => "struct", TypeKind.Enum => "enum",
                    TypeKind.Delegate => "delegate", _ => "class",
                };
                if (DerivesFromAny(t, out var which)) flags.Add(which!.EndsWith("ScriptableObject") ? "unity-so" : "unity-component");
                break;
            case IMethodSymbol m:
                kind = m.MethodKind == MethodKind.Constructor || m.MethodKind == MethodKind.StaticConstructor ? "ctor" : "method";
                if (m.ContainingType is { } ct && DerivesFromAny(ct, out _) && UnityMessages.Contains(m.Name)) flags.Add("unity-message");
                if (m.IsAsync) flags.Add("async");
                if (m.ReturnType.Name is "IEnumerator") flags.Add("coroutine");
                if (m.IsExtensionMethod) flags.Add("extension");
                if (m.GetAttributes().Any(a => a.AttributeClass is { } ac && EntryAttributes.Contains(ac.Name))) flags.Add("entry");
                if (m.GetAttributes().Any(a => a.AttributeClass is { } tc && TestAttributes.Contains(tc.Name))) flags.Add("test");
                break;
            case IPropertySymbol:
                kind = "property";
                break;
            case IEventSymbol:
                kind = "event";
                break;
            case IFieldSymbol f:
                kind = "field";
                if (f.IsConst) flags.Add("const");
                if (IsSerialized(f)) flags.Add("serialized");
                break;
            default:
                kind = s.Kind.ToString().ToLowerInvariant();
                break;
        }
        var loc = decl.GetLocation().GetLineSpan();
        var container = s.ContainingType != null ? IdOf(s.ContainingType) : s.ContainingNamespace?.ToDisplayString();
        string[]? parts = null;
        if (s is INamedTypeSymbol && s.Locations.Length > 1)
            parts = s.Locations.Where(l => l.IsInSource && l.SourceTree is { } t && _u.IsUserSource(t.FilePath))
                     .Select(l => Rel(l.SourceTree!.FilePath)).Distinct().OrderBy(x => x, StringComparer.Ordinal).ToArray();
        var (sigLine, sigEnd) = HeaderLines(decl);
        PartRange[]? ranges = null;
        // every declaration of a partial type (two in one file count too)
        if (s is INamedTypeSymbol && s.DeclaringSyntaxReferences.Count(r => _u.IsUserSource(r.SyntaxTree.FilePath)) > 1)
            ranges = s.DeclaringSyntaxReferences
                .Where(r => _u.IsUserSource(r.SyntaxTree.FilePath))
                .Select(r =>
                {
                    var d = r.GetSyntax();
                    var span = d.GetLocation().GetLineSpan();
                    var (a, b) = HeaderLines(d);
                    return new PartRange(Rel(span.Path), span.StartLinePosition.Line + 1, span.EndLinePosition.Line + 1, a, b);
                })
                .OrderBy(r => r.File, StringComparer.Ordinal).ThenBy(r => r.Line).ToArray();
        var node = new Node(id, kind, s.Name, container, assembly, Rel(loc.Path), loc.StartLinePosition.Line + 1,
                            loc.EndLinePosition.Line + 1, sigLine, sigEnd, flags.ToArray(), parts is { Length: > 1 } ? parts : null,
                            AccessorLines(decl), ranges);
        // Declared more than once (partial types, a partial method and its body, one id in two assemblies): keep the
        // declaration with a body, then the smallest (file, line), so runs are repeatable whatever the thread order.
        var rank = decl is BaseMethodDeclarationSyntax { Body: null, ExpressionBody: null } ? 1 : 0;
        lock (Nodes)
        {
            if (!Nodes.TryGetValue(id, out var old) || NodeRank.GetValueOrDefault(id) is var oldRank && (rank < oldRank ||
                rank == oldRank && (string.CompareOrdinal(node.File, old.File) is var c && (c < 0 || c == 0 && node.Line < old.Line))))
            {
                Nodes[id] = node;
                NodeRank[id] = rank;
            }
        }
    }

    /// <summary>Project types a field is declared with (T, T[], List&lt;T&gt;, Dictionary&lt;K, T&gt;…) →
    /// <c>field-type</c>: a [Serializable] class is stored in the prefabs / scenes of the scripts holding such fields.</summary>
    void FieldType(IFieldSymbol f, SyntaxNode site)
    {
        foreach (var t in TypesIn(f.Type, 0))
            if (InSource(t)) AddEdge(f, t, "field-type", site);
    }

    static IEnumerable<INamedTypeSymbol> TypesIn(ITypeSymbol t, int depth)
    {
        if (depth > 3) yield break;
        switch (t)
        {
            case IArrayTypeSymbol a:
                foreach (var x in TypesIn(a.ElementType, depth + 1)) yield return x;
                break;
            case INamedTypeSymbol n:
                yield return n.OriginalDefinition;
                foreach (var ta in n.TypeArguments)
                    foreach (var x in TypesIn(ta, depth + 1)) yield return x;
                break;
        }
    }

    /// <summary>Lines of a declaration's header — where a rename or a signature change shows — without the attribute
    /// lists above it (a changed [Tooltip] is not a new signature) and without the body.</summary>
    static (int, int) HeaderLines(SyntaxNode decl)
    {
        var attrs = decl switch
        {
            MemberDeclarationSyntax m => m.AttributeLists,
            _ => default,
        };
        var start = attrs.Count > 0 ? attrs.Last().GetLastToken().GetNextToken().SpanStart : decl.SpanStart;
        var end = decl switch
        {
            BaseMethodDeclarationSyntax m => m.ParameterList.Span.End,
            DelegateDeclarationSyntax d => d.ParameterList.Span.End,
            IndexerDeclarationSyntax ix => ix.ParameterList.Span.End,
            BaseTypeDeclarationSyntax t => t.BaseList?.Span.End
                                           ?? (t as TypeDeclarationSyntax)?.TypeParameterList?.Span.End ?? t.Identifier.Span.End,
            PropertyDeclarationSyntax p => p.Identifier.Span.End,
            EventDeclarationSyntax e => e.Identifier.Span.End,
            BaseFieldDeclarationSyntax f => f.Declaration.Variables[0].Identifier.Span.End,
            VariableDeclaratorSyntax v => v.Identifier.Span.End,
            EnumMemberDeclarationSyntax em => em.Identifier.Span.End,
            _ => decl.Span.End,
        };
        if (decl is VariableDeclaratorSyntax vd) start = vd.Identifier.SpanStart;
        if (end < start) end = start;
        var tree = decl.SyntaxTree;
        return (tree.GetLineSpan(new Microsoft.CodeAnalysis.Text.TextSpan(start, 0)).StartLinePosition.Line + 1,
                tree.GetLineSpan(new Microsoft.CodeAnalysis.Text.TextSpan(end, 0)).StartLinePosition.Line + 1);
    }

    /// <summary>[get first, get last, set first, set last] lines of a property / indexer (add / remove of an event);
    /// an expression body is a getter. An auto-property with an initializer (<c>{ get; set; } = Make();</c>) holds no
    /// code but the initializer, which runs when the object is made: the whole declaration counts as the getter (read
    /// side, like a field's initializer) and the setter as empty. Null for anything else.</summary>
    static int[]? AccessorLines(SyntaxNode decl)
    {
        if (decl is not BasePropertyDeclarationSyntax bp) return null;
        int L(int pos) => decl.SyntaxTree.GetLineSpan(new Microsoft.CodeAnalysis.Text.TextSpan(pos, 0)).StartLinePosition.Line + 1;
        var r = new int[4];
        if (bp is PropertyDeclarationSyntax { Initializer: { } init })
        {
            r[0] = L(bp.SpanStart);
            r[1] = L(init.Span.End);
            return r;
        }
        var arrow = (bp as PropertyDeclarationSyntax)?.ExpressionBody ?? (bp as IndexerDeclarationSyntax)?.ExpressionBody;
        if (arrow != null) { r[0] = L(arrow.SpanStart); r[1] = L(arrow.Span.End); return r; }
        if (bp.AccessorList == null) return null;
        foreach (var a in bp.AccessorList.Accessors)
        {
            var i = a.Keyword.Kind() switch
            {
                SyntaxKind.GetKeyword or SyntaxKind.AddKeyword => 0,
                SyntaxKind.SetKeyword or SyntaxKind.InitKeyword or SyntaxKind.RemoveKeyword => 2,
                _ => -1,
            };
            if (i < 0) continue;
            r[i] = L(a.SpanStart);
            r[i + 1] = L(a.Span.End);
        }
        return r;
    }

    static bool ImplementsInterface(ISymbol s)
    {
        if (s.IsStatic || s.ContainingType is not { } t) return false;
        if (s is IMethodSymbol { ExplicitInterfaceImplementations.Length: > 0 }
            or IPropertySymbol { ExplicitInterfaceImplementations.Length: > 0 }
            or IEventSymbol { ExplicitInterfaceImplementations.Length: > 0 }) return true;
        foreach (var i in t.AllInterfaces)
            foreach (var im in i.GetMembers(s.Name))
                if (SymbolEqualityComparer.Default.Equals(t.FindImplementationForInterfaceMember(im), s)) return true;
        return false;
    }

    static bool IsSerialized(IFieldSymbol f)
    {
        if (f.IsStatic || f.IsConst || f.IsReadOnly) return false;
        var attrs = f.GetAttributes().Select(a => a.AttributeClass?.Name ?? "").ToList();
        if (attrs.Contains("NonSerializedAttribute")) return false;
        var owner = f.ContainingType;
        var serializableOwner = DerivesFromAny(owner, out _) ||
                                owner.GetAttributes().Any(a => a.AttributeClass?.Name == "SerializableAttribute");
        if (!serializableOwner) return false;
        return f.DeclaredAccessibility == Accessibility.Public ||
               attrs.Contains("SerializeField") || attrs.Contains("SerializeFieldAttribute") ||
               attrs.Contains("SerializeReference") || attrs.Contains("SerializeReferenceAttribute");
    }

    void Walk(CSharpCompilation comp, SyntaxTree tree, bool countUnresolved = true)
    {
        _countUnresolved.Value = countUnresolved;
        _walking.Value = comp.AssemblyName!;
        var model = comp.GetSemanticModel(tree);
        var asm = comp.AssemblyName!;
        foreach (var decl in tree.GetRoot().DescendantNodes().OfType<MemberDeclarationSyntax>())
        {
            switch (decl)
            {
                case BaseTypeDeclarationSyntax or DelegateDeclarationSyntax:
                    if (model.GetDeclaredSymbol(decl) is INamedTypeSymbol type)
                    {
                        AddNode(type, asm, decl);
                        TypeRelations(type);
                    }
                    break;
                case EnumMemberDeclarationSyntax em:
                    if (model.GetDeclaredSymbol(em) is { } es)
                    {
                        AddNode(es, asm, em);
                        if (em.EqualsValue != null) Usages(model, es, em.EqualsValue);
                    }
                    break;
                case BaseFieldDeclarationSyntax fd:
                    foreach (var v in fd.Declaration.Variables)
                        if (model.GetDeclaredSymbol(v) is { } fs)
                        {
                            // One variable: the whole declaration (attributes, type) is its range, like methods.
                            AddNode(fs, asm, fd.Declaration.Variables.Count == 1 ? fd : v);
                            if (fs is IFieldSymbol f) FieldType(f, fd.Declaration.Type);
                            if (v.Initializer != null) Usages(model, fs, v.Initializer);
                        }
                    break;
                case BaseMethodDeclarationSyntax or BasePropertyDeclarationSyntax:
                    if (model.GetDeclaredSymbol(decl) is { } ms)
                    {
                        AddNode(ms, asm, decl);
                        MemberRelations(ms);
                        Usages(model, ms, decl);
                    }
                    break;
            }
        }
    }

    void TypeRelations(INamedTypeSymbol type)
    {
        if (type.BaseType is { } b) AddEdge(type, b, "inherits");
        foreach (var i in type.Interfaces) AddEdge(type, i, "implements");
        foreach (var iface in type.AllInterfaces)
        {
            if (!InSource(iface.OriginalDefinition)) continue;
            foreach (var m in iface.GetMembers())
            {
                var impl = type.FindImplementationForInterfaceMember(m);
                if (impl != null && SymbolEqualityComparer.Default.Equals(impl.ContainingType, type))
                    AddEdge(impl, m, "implements");
            }
        }
    }

    void MemberRelations(ISymbol s)
    {
        switch (s)
        {
            case IMethodSymbol { OverriddenMethod: { } o }: AddEdge(s, o, "overrides"); break;
            case IPropertySymbol { OverriddenProperty: { } o }: AddEdge(s, o, "overrides"); break;
            case IEventSymbol { OverriddenEvent: { } o }: AddEdge(s, o, "overrides"); break;
        }
    }

    /// <summary>The field/event/property an invocation is made on: <c>x.M()</c>, <c>x?.M()</c>, or <c>x()</c> for delegates.</summary>
    static ISymbol? Receiver(SemanticModel model, InvocationExpressionSyntax inv, bool delegateCall)
    {
        ExpressionSyntax? target = inv.Expression switch
        {
            MemberAccessExpressionSyntax ma when !delegateCall || ma.Name.Identifier.Text == "Invoke" => ma.Expression,
            MemberBindingExpressionSyntax when inv.Parent is ConditionalAccessExpressionSyntax ca => ca.Expression,
            _ when delegateCall => inv.Expression,
            _ => null,
        };
        return target != null && model.GetSymbolInfo(target).Symbol is { } s && s is IFieldSymbol or IEventSymbol or IPropertySymbol ? s : null;
    }

    static bool IsInvokedName(GenericNameSyntax gn)
    {
        SyntaxNode e = gn.Parent is MemberAccessExpressionSyntax ma && ma.Name == gn ? ma
                     : gn.Parent is MemberBindingExpressionSyntax mb ? mb : gn;
        return e.Parent is InvocationExpressionSyntax inv && inv.Expression == e;
    }

    /// <summary>A type named in code (typeof, cast, is/as, pattern, generic argument of a call) → <c>type-ref</c>.</summary>
    void TypeRef(SemanticModel model, ISymbol owner, ExpressionSyntax type)
    {
        var t = model.GetTypeInfo(type).Type;
        while (t is IArrayTypeSymbol at) t = at.ElementType;
        if (t is INamedTypeSymbol { IsTupleType: false } nt) AddEdge(owner, nt, "type-ref", type);
    }

    static bool IsUnityEvent(ITypeSymbol? t)
    {
        for (; t != null; t = t.BaseType)
            if (t.ToDisplayString() == "UnityEngine.Events.UnityEventBase") return true;
        return false;
    }

    /// <summary>Members worth recording the object for: instance members of a class that may be derived from (not
    /// sealed, not a struct) or of an interface.</summary>
    static bool Dispatchable(ISymbol target)
    {
        if (target.IsStatic || target.ContainingType is not { } t) return false;
        if (target is IMethodSymbol { MethodKind: MethodKind.Constructor or MethodKind.StaticConstructor }) return false;
        return t.TypeKind == TypeKind.Interface || (t.TypeKind == TypeKind.Class && !t.IsSealed);
    }

    /// <summary>Type code of an object (see <see cref="EdgeInfo.Recv"/>).</summary>
    string TypeCode(ITypeSymbol? t)
    {
        switch (t)
        {
            case ITypeParameterSymbol tp:
                if (tp.TypeParameterKind == TypeParameterKind.Method)
                    // a local function's own type parameter says nothing about the member the edge starts from
                    return tp.DeclaringMethod is { MethodKind: MethodKind.LocalFunction } ? "?" : "tm" + tp.Ordinal;
                return "tc" + tp.Ordinal;
            case INamedTypeSymbol nt when InSource(nt.OriginalDefinition):
                return IdOf(nt.OriginalDefinition);
            default:
                return "?";
        }
    }

    /// <summary>The object a use of `target` runs on. `expr` = the name, member access or member binding naming the
    /// member (without the invocation).</summary>
    string? ReceiverCode(SemanticModel model, ISymbol? target, SyntaxNode expr)
    {
        if (target is null or IMethodSymbol { ReducedFrom: not null } || !Dispatchable(Normalize(target))) return null;
        switch (expr)
        {
            case MemberAccessExpressionSyntax ma:
                return ma.Expression switch
                {
                    ThisExpressionSyntax => "s",
                    BaseExpressionSyntax => "b",
                    var e => TypeCode(model.GetTypeInfo(e).Type),
                };
            case MemberBindingExpressionSyntax mb:
                for (var p = mb.Parent; p != null; p = p.Parent)
                    if (p is ConditionalAccessExpressionSyntax ca && ca.WhenNotNull.Span.Contains(mb.Span))
                        return TypeCode(model.GetTypeInfo(ca.Expression).Type);
                return "?";
            default:
                // `new X { Prop = 1 }`, `Child = { F = 2 }`, `x with { P = 1 }`: the object being initialized
                if (expr.Parent is AssignmentExpressionSyntax { Parent: InitializerExpressionSyntax init } asg && asg.Left == expr)
                    return init.Parent switch
                    {
                        BaseObjectCreationExpressionSyntax created => TypeCode(model.GetTypeInfo(created).Type),
                        WithExpressionSyntax with => TypeCode(model.GetTypeInfo(with).Type),
                        AssignmentExpressionSyntax outer => TypeCode(model.GetTypeInfo(outer.Left).Type),
                        _ => "?",
                    };
                // `a is { P: 3 }` (the object tested), `[Attr(Name = "x")]` (the attribute): not this
                if (expr.Parent is NameColonSyntax or ExpressionColonSyntax or NameEqualsSyntax) return "?";
                return "s";
        }
    }

    /// <summary>Type arguments of a call to a generic method, as "g:" + codes.</summary>
    string? TypeArgCodes(IMethodSymbol m)
    {
        if (!m.IsGenericMethod || m.ReducedFrom != null || m.TypeArguments.Length == 0) return null;
        return "g:" + string.Join(",", m.TypeArguments.Select(TypeCode));
    }

    /// <summary>Read (1), write (2) or both (3) for a field / property / event named by `expr` (name or member access).</summary>
    static int AccessOf(SyntaxNode expr, SemanticModel model)
    {
        var e = expr;
        while (e.Parent is ParenthesizedExpressionSyntax) e = e.Parent;
        if (e.Parent is NameEqualsSyntax) return 2;              // [Attr(Name = "x")]: the attribute's setter
        // A struct field changed through a part of it writes the field: `pos.x = 1`, `pos.a.b = 1`, `pos[0] = 1`,
        // `pos.Normalize()` (a method of the struct that is not readonly), `pos.Ext()` with `this ref`
        if (model.GetTypeInfo(e).Type is { IsValueType: true, TypeKind: not TypeKind.Enum } structType)
        {
            if (e.Parent is MemberAccessExpressionSyntax part && part.Expression == e)
            {
                var member = model.GetSymbolInfo(part).Symbol;
                if (member is IFieldSymbol or IPropertySymbol)
                    return (AccessOf(part, model) & 2) != 0 ? 3 : 1;
                if (member is IMethodSymbol call && part.Parent is InvocationExpressionSyntax inv && inv.Expression == part)
                    return MutatesStruct(call, structType) ? 3 : 1;
            }
            if (e.Parent is ElementAccessExpressionSyntax index && index.Expression == e)
                return (AccessOf(index, model) & 2) != 0 ? 3 : 1;
            // `new H { pos = { x = 1 } }`: fills the struct field in place
            if (e.Parent is AssignmentExpressionSyntax fill && fill.Left == e && fill.Right is InitializerExpressionSyntax
                && fill.Parent is InitializerExpressionSyntax)
                return 3;
        }
        switch (e.Parent)
        {
            // `ref int r = ref field;` / `return ref field;` / `ref field` passed on: whoever holds the ref may write
            // it; `ref readonly` cannot
            case RefExpressionSyntax r:
                return RefReadOnly(r, model) ? 1 : 3;
            // `Child = { F = 2 }` (nested initializer): reads Child and fills it, never sets it
            case AssignmentExpressionSyntax a when a.Left == e && a.Right is InitializerExpressionSyntax
                                                && a.Parent is InitializerExpressionSyntax:
                return 1;
            case AssignmentExpressionSyntax a when a.Left == e:
                return a.IsKind(SyntaxKind.SimpleAssignmentExpression) ? 2 : 3;
            case PrefixUnaryExpressionSyntax u when u.IsKind(SyntaxKind.PreIncrementExpression) || u.IsKind(SyntaxKind.PreDecrementExpression):
                return 3;
            case PostfixUnaryExpressionSyntax u when u.IsKind(SyntaxKind.PostIncrementExpression) || u.IsKind(SyntaxKind.PostDecrementExpression):
                return 3;
            case ArgumentSyntax arg:
                if (arg.RefKindKeyword.IsKind(SyntaxKind.OutKeyword)) return 2;
                if (arg.RefKindKeyword.IsKind(SyntaxKind.RefKeyword)) return 3;
                // (a, (b, c)) = …: deconstruction writes each element, nested tuples too
                SyntaxNode t = arg;
                while (t is ArgumentSyntax { Parent: TupleExpressionSyntax tup })
                {
                    if (tup.Parent is AssignmentExpressionSyntax da && da.Left == tup) return 2;
                    t = tup.Parent!;
                }
                return 1;
            default:
                return 1;
        }
    }

    /// <summary>A call that may change the struct it runs on: an instance method of the struct not marked
    /// readonly (object's ToString / Equals / GetHashCode aside), or an extension taking it by <c>this ref</c>.</summary>
    static bool MutatesStruct(IMethodSymbol m, ITypeSymbol structType)
    {
        if (m.ReducedFrom is { } ext)
            return ext.Parameters.Length > 0 && ext.Parameters[0].RefKind == RefKind.Ref;
        if (m.IsStatic || m.IsReadOnly || m.Name is "ToString" or "Equals" or "GetHashCode" or "GetType" or "CompareTo")
            return false;
        return SymbolEqualityComparer.Default.Equals(m.ContainingType?.OriginalDefinition, structType.OriginalDefinition);
    }

    /// <summary>A <c>ref x</c> that only gives read access: stored in a <c>ref readonly</c> local (declared or
    /// re-pointed with <c>r = ref x</c>) or returned from a member returning <c>ref readonly</c>.</summary>
    static bool RefReadOnly(RefExpressionSyntax r, SemanticModel model)
    {
        if (r.Parent is AssignmentExpressionSyntax a && a.Right == r)
            return model.GetSymbolInfo(a.Left).Symbol is ILocalSymbol { RefKind: RefKind.RefReadOnly }
                or IParameterSymbol { RefKind: RefKind.In or RefKind.RefReadOnlyParameter };
        if (r.Parent is EqualsValueClauseSyntax { Parent: VariableDeclaratorSyntax { Parent: VariableDeclarationSyntax vd } })
            return vd.Type is RefTypeSyntax rt && rt.ReadOnlyKeyword.IsKind(SyntaxKind.ReadOnlyKeyword);
        if (r.Parent is ReturnStatementSyntax or ArrowExpressionClauseSyntax)
            return model.GetEnclosingSymbol(r.SpanStart) switch
            {
                IMethodSymbol m => m.RefKind == RefKind.RefReadOnly,
                IPropertySymbol p => p.RefKind == RefKind.RefReadOnly,
                _ => false,
            };
        return false;
    }

    static bool InNameof(SyntaxNode n)
    {
        for (var p = n.Parent; p != null && p is not StatementSyntax and not MemberDeclarationSyntax; p = p.Parent)
            if (p is InvocationExpressionSyntax { Expression: IdentifierNameSyntax { Identifier.Text: "nameof" } }) return true;
        return false;
    }

    void Usages(SemanticModel model, ISymbol owner, SyntaxNode body)
    {
        foreach (var n in body.DescendantNodes())
        {
            switch (n)
            {
                case InvocationExpressionSyntax inv:
                {
                    var info = model.GetSymbolInfo(inv);
                    if ((info.Symbol ?? info.CandidateSymbols.FirstOrDefault()) is IMethodSymbol m)
                    {
                        if (m.MethodKind == MethodKind.DelegateInvoke)
                            AddEdge(owner, Receiver(model, inv, delegateCall: true), "raises", inv);
                        else if (m.Name is "AddListener" or "RemoveListener" or "Invoke" && IsUnityEvent(m.ContainingType))
                        {
                            // UnityEvent wired from code: myEvent.AddListener(Handler) / RemoveListener / Invoke.
                            var recv = Receiver(model, inv, delegateCall: false);
                            var kind = m.Name switch { "AddListener" => "subscribes", "RemoveListener" => "unsubscribes", _ => "raises" };
                            AddEdge(owner, recv, kind, inv);
                            if (recv != null && kind == "subscribes" && inv.ArgumentList.Arguments.Count > 0 &&
                                model.GetSymbolInfo(inv.ArgumentList.Arguments[0].Expression).Symbol is IMethodSymbol { MethodKind: MethodKind.Ordinary } h)
                                AddEdge(h, recv, "handles");   // lines: on the subscribes edge
                        }
                        else
                        {
                            StringCall(model, owner, inv, m);
                            AddEdge(owner, m, "calls", inv, ReceiverCode(model, m, inv.Expression), 0, TypeArgCodes(m));
                        }
                    }
                    else if (inv.Expression is not IdentifierNameSyntax { Identifier.Text: "nameof" } && _countUnresolved.Value)
                        Interlocked.Increment(ref Unresolved);
                    break;
                }
                case ConstructorInitializerSyntax ci:   // : base(...) / : this(...)
                    if (model.GetSymbolInfo(ci).Symbol is IMethodSymbol bc) AddEdge(owner, bc, "calls", ci);
                    break;
                case TypeOfExpressionSyntax to:
                    TypeRef(model, owner, to.Type);
                    break;
                case CastExpressionSyntax ce:
                    TypeRef(model, owner, ce.Type);
                    break;
                case BinaryExpressionSyntax be when be.IsKind(SyntaxKind.IsExpression) || be.IsKind(SyntaxKind.AsExpression):
                    TypeRef(model, owner, be.Right);
                    break;
                case DeclarationPatternSyntax dp:
                    TypeRef(model, owner, dp.Type);
                    break;
                case TypePatternSyntax tp:
                    TypeRef(model, owner, tp.Type);
                    break;
                case RecursivePatternSyntax { Type: { } rpt }:
                    TypeRef(model, owner, rpt);
                    break;
                case TypeArgumentListSyntax tal when tal.Parent is GenericNameSyntax gn && IsInvokedName(gn):
                    // GetComponent<T>(), AddComponent<T>(), FindObjectOfType<T>(), Resources.Load<T>()...
                    foreach (var ta in tal.Arguments) TypeRef(model, owner, ta);
                    break;
                case BaseObjectCreationExpressionSyntax oc:
                    if (model.GetSymbolInfo(oc).Symbol is IMethodSymbol ctor)
                        AddEdge(owner, InSource(ctor) ? ctor : ctor.ContainingType, "creates", oc);
                    break;
                case AssignmentExpressionSyntax asg when asg.IsKind(SyntaxKind.AddAssignmentExpression) || asg.IsKind(SyntaxKind.SubtractAssignmentExpression):
                {
                    var left = model.GetSymbolInfo(asg.Left).Symbol;
                    var isDelegateTarget = left is IEventSymbol ||
                        (left is IFieldSymbol f && f.Type.TypeKind == TypeKind.Delegate) ||
                        (left is IPropertySymbol p && p.Type.TypeKind == TypeKind.Delegate);
                    if (!isDelegateTarget) break;
                    var sub = asg.IsKind(SyntaxKind.AddAssignmentExpression);
                    AddEdge(owner, left, sub ? "subscribes" : "unsubscribes", asg);
                    if (sub && model.GetSymbolInfo(asg.Right).Symbol is IMethodSymbol handler && handler.MethodKind == MethodKind.Ordinary)
                        AddEdge(handler, left, "handles");
                    break;
                }
                case SimpleNameSyntax name:
                {
                    // Root of the access expression this name belongs to (a.b.Name → the member access).
                    SyntaxNode exprRoot = name.Parent switch
                    {
                        MemberAccessExpressionSyntax ma when ma.Name == name => ma,
                        MemberBindingExpressionSyntax mb => mb,
                        _ => name,
                    };
                    if (exprRoot.Parent is InvocationExpressionSyntax call && call.Expression == exprRoot) break; // handled above
                    if (InNameof(name)) break;                    // nameof(P) names P, it runs nothing
                    var sym = model.GetSymbolInfo(name).Symbol;
                    switch (sym)
                    {
                        case IMethodSymbol { MethodKind: MethodKind.Ordinary or MethodKind.ReducedExtension } mg:
                            // method group: AddListener(OnClick), delegates
                            AddEdge(owner, mg, "references", name, ReceiverCode(model, mg, exprRoot));
                            break;
                        case IEventSymbol when exprRoot.Parent is AssignmentExpressionSyntax sub && sub.Left == exprRoot
                                               && (sub.IsKind(SyntaxKind.AddAssignmentExpression) || sub.IsKind(SyntaxKind.SubtractAssignmentExpression)):
                            break;                                // `ev += h` / `ev -= h`: the (un)subscribes edge above
                        case IFieldSymbol or IPropertySymbol or IEventSymbol:
                            AddEdge(owner, sym, "uses", name, ReceiverCode(model, sym, exprRoot), AccessOf(exprRoot, model));
                            break;
                    }
                    break;
                }
            }
        }
    }
}
