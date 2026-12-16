using System.Diagnostics;
using System.Text;
using System.Text.Json;
using CodeMap;

// Usage: CodeMapIndexer --project <Unity project dir> --out <code.json> [--root <dir for relative paths>]
//        [--previous <code.json of the last build> --salt <hash of the indexer sources>]
// Read-only on the project: reads Unity-generated *.csproj and sources, writes only --out. With --previous, an
// assembly whose fingerprint (csproj, files, salt, referenced assemblies) did not change is copied from it.
Console.OutputEncoding = Encoding.UTF8;
string? Arg(string name) { var i = Array.IndexOf(args, name); return i >= 0 && i + 1 < args.Length ? args[i + 1] : null; }

var project = Arg("--project");
var outPath = Arg("--out");
if (project == null || outPath == null)
{
    Console.Error.WriteLine("Usage: CodeMapIndexer --project <Unity project dir> --out <code.json> [--root <dir>]");
    return 1;
}
project = Path.GetFullPath(project);
var root = Arg("--root") is { } r ? Path.GetFullPath(r) : FindGitRoot(project) ?? project;

var total = Stopwatch.StartNew();
void Log(string s) => Console.WriteLine(s);

var u = UnityCompilations.Load(project, Arg("--salt") ?? "");
if (u.Indexed.Count == 0)
{
    Console.WriteLine("KHÔNG CHẠY: không thấy *.csproj do Unity sinh có file nguồn trong project " +
                      "(mở project trong Unity một lần, hoặc Preferences > External Tools > Regenerate project files).");
    return 2;
}
Log($"csproj: {u.All.Count} tổng, {u.Indexed.Count} có code của project");

var sw = Stopwatch.StartNew();
u.Build(Log);
var tBuild = sw.Elapsed.TotalSeconds;

sw.Restart();
var g = new GraphBuilder(u, root);
if (Arg("--previous") is { } prev && File.Exists(prev))
{
    try { Previous.Load(prev, g, u, root, project, Log); }
    catch (Exception ex) when (ex is JsonException or IOException or InvalidOperationException or KeyNotFoundException or FormatException)
    {
        Log($"  (không dùng lại được bản đồ trước: {ex.Message} → đọc lại toàn bộ)");
        g.Reused.Clear(); g.Nodes.Clear(); g.Edges.Clear(); g.StringCalls.Clear(); g.PerAssembly.Clear();
    }
}
g.Run(Log);
var tIndex = sw.Elapsed.TotalSeconds;

sw.Restart();
Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outPath))!);
using (var fs = File.Create(outPath))
using (var w = new Utf8JsonWriter(fs))
{
    w.WriteStartObject();
    w.WriteNumber("version", Previous.Version); // see Previous.Version
    w.WriteString("generated", DateTime.Now.ToString("s"));
    w.WriteString("root", root.Replace('\\', '/'));
    w.WriteString("project", Path.GetRelativePath(root, project).Replace('\\', '/'));
    w.WriteStartObject("stats");
    w.WriteNumber("nodes", g.Nodes.Count);
    w.WriteNumber("edges", g.Edges.Count);
    w.WriteNumber("unresolvedCalls", g.Unresolved);
    w.WriteNumber("externalTargetsDropped", g.ExternalTargets);
    w.WriteNumber("stringCalls", g.StringCalls.Count);
    w.WriteNumber("stringCallsDynamic", g.StringCallsDynamic);
    w.WriteNumber("secondsCompile", Math.Round(tBuild, 1));
    w.WriteNumber("secondsIndex", Math.Round(tIndex, 1));
    w.WriteStartObject("edgesOnlyInPlayerVariants");
    foreach (var (k, v) in g.VariantEdges.OrderBy(x => x.Key)) w.WriteNumber(k, v);
    w.WriteEndObject();
    w.WriteStartObject("edgesDroppedNoNode");
    foreach (var (k, v) in g.DroppedNoNode.OrderBy(x => x.Key)) w.WriteNumber(k, v);
    w.WriteEndObject();
    w.WriteStartObject("compileErrors");
    foreach (var (k, v) in g.CompileErrors.OrderBy(x => x.Key)) w.WriteNumber(k, v);
    w.WriteEndObject();
    w.WriteNumber("assembliesReused", g.Reused.Count);
    w.WriteEndObject();
    // per assembly: fingerprint + counters, for the next build to reuse unchanged assemblies
    var shares = g.Shares();
    w.WriteStartObject("assemblies");
    foreach (var (asm, fp) in u.Fingerprints.OrderBy(x => x.Key))
    {
        var st = g.PerAssembly.GetValueOrDefault(asm) ?? new GraphBuilder.AsmStats();
        w.WriteStartObject(asm);
        w.WriteString("fp", fp);
        w.WriteNumber("unresolved", st.Unresolved);
        w.WriteNumber("external", st.External);
        w.WriteNumber("dynamic", st.Dynamic);
        w.WriteNumber("errors", st.Errors);
        w.WriteStartObject("variants");
        foreach (var (k, v) in st.Variants.OrderBy(x => x.Key)) w.WriteNumber(k, v);
        w.WriteEndObject();
        w.WriteStartArray("shares");
        var with = new SortedSet<string>(shares.GetValueOrDefault(asm) ?? new SortedSet<string>(), StringComparer.Ordinal);
        if (g.Reused.Contains(asm)) with.UnionWith(st.OldShares);
        foreach (var other in with) w.WriteStringValue(other);
        w.WriteEndArray();
        w.WriteEndObject();
    }
    w.WriteEndObject();
    w.WriteStartArray("notes");
    foreach (var n in u.Notes) w.WriteStringValue(n);
    w.WriteEndArray();

    w.WriteStartArray("nodes");
    foreach (var n in g.Nodes.Values.OrderBy(n => n.File, StringComparer.Ordinal).ThenBy(n => n.Line).ThenBy(n => n.Id, StringComparer.Ordinal))
    {
        w.WriteStartObject();
        w.WriteString("id", n.Id);
        w.WriteString("k", n.Kind);
        w.WriteString("n", n.Name);
        if (n.Container != null) w.WriteString("c", n.Container);
        w.WriteString("a", n.Assembly);
        w.WriteString("f", n.File);
        w.WriteNumber("l", n.Line);
        w.WriteNumber("le", n.EndLine);
        w.WriteNumber("sl", n.SigLine);
        w.WriteNumber("se", n.SigEnd);
        if (n.Parts != null)
        {
            w.WriteStartArray("fp");
            foreach (var f in n.Parts) w.WriteStringValue(f);
            w.WriteEndArray();
        }
        if (n.Flags.Length > 0)
        {
            w.WriteStartArray("fl");
            foreach (var f in n.Flags) w.WriteStringValue(f);
            w.WriteEndArray();
        }
        if (n.PartRanges != null)
        {
            w.WriteStartArray("pr");   // [file, first line, last line, header first, header last] per declaration
            foreach (var pr in n.PartRanges)
            {
                w.WriteStartArray();
                w.WriteStringValue(pr.File);
                w.WriteNumberValue(pr.Line);
                w.WriteNumberValue(pr.EndLine);
                w.WriteNumberValue(pr.SigLine);
                w.WriteNumberValue(pr.SigEnd);
                w.WriteEndArray();
            }
            w.WriteEndArray();
        }
        if (n.Accessors != null)
        {
            w.WriteStartArray("ax");
            foreach (var x in n.Accessors) w.WriteNumberValue(x);
            w.WriteEndArray();
        }
        w.WriteEndObject();
    }
    w.WriteEndArray();

    // [src, dst, kind, first line, {ls: every line when several, rv: receivers, w: read/write}?]
    w.WriteStartArray("edges");
    foreach (var (e, info) in g.Edges.OrderBy(x => x.Key.Src).ThenBy(x => x.Key.Kind).ThenBy(x => x.Key.Dst))
    {
        w.WriteStartArray();
        w.WriteStringValue(e.Src);
        w.WriteStringValue(e.Dst);
        w.WriteStringValue(e.Kind);
        w.WriteNumberValue(info.Line);
        Previous.WriteExtra(w, info);
        w.WriteEndArray();
    }
    w.WriteEndArray();

    // [handler, event, [assemblies whose code made the edge]] — for the next build's reuse (Previous.cs)
    w.WriteStartArray("handlesOrigin");
    foreach (var ((src, dst), asms) in g.HandlesOrigin.OrderBy(x => x.Key.Src).ThenBy(x => x.Key.Dst))
    {
        if (!g.Edges.ContainsKey((src, dst, "handles"))) continue;
        w.WriteStartArray();
        w.WriteStringValue(src);
        w.WriteStringValue(dst);
        w.WriteStartArray();
        foreach (var a in asms.Keys.OrderBy(x => x, StringComparer.Ordinal)) w.WriteStringValue(a);
        w.WriteEndArray();
        w.WriteEndArray();
    }
    w.WriteEndArray();

    // [owner, api, string, receiver type id or "", line] — unity_wiring.py turns these into string-call / res-load edges
    w.WriteStartArray("stringCalls");
    foreach (var (c, line) in g.StringCalls.OrderBy(x => x.Key.Owner).ThenBy(x => x.Key.Api).ThenBy(x => x.Key.Value).ThenBy(x => x.Key.Receiver))
    {
        w.WriteStartArray();
        w.WriteStringValue(c.Owner);
        w.WriteStringValue(c.Api);
        w.WriteStringValue(c.Value);
        w.WriteStringValue(c.Receiver);
        w.WriteNumberValue(line);
        w.WriteEndArray();
    }
    w.WriteEndArray();
    w.WriteEndObject();
}
var tWrite = sw.Elapsed.TotalSeconds;

Log("");
Log($"Nút: {g.Nodes.Count:N0} · cạnh: {g.Edges.Count:N0} · lời gọi không nối được: {g.Unresolved:N0} · cạnh tới code ngoài (bỏ): {g.ExternalTargets:N0}");
Log($"Gọi bằng chuỗi (Invoke/SendMessage/StartCoroutine/Resources.Load…): {g.StringCalls.Count:N0} chuỗi hằng · {g.StringCallsDynamic:N0} chuỗi ghép lúc chạy (không nối được)");
if (g.DroppedNoNode.Count > 0)
    Log("Cạnh bỏ vì một đầu không có nút: " + string.Join(", ", g.DroppedNoNode.OrderBy(x => x.Key).Select(x => $"{x.Key} {x.Value:N0}")));
Log($"Thời gian: compile {tBuild:F1}s · index {tIndex:F1}s · ghi {tWrite:F1}s · tổng {total.Elapsed.TotalSeconds:F1}s"
    + (g.Reused.Count > 0 ? $" · dùng lại {g.Reused.Count}/{u.Fingerprints.Count} assembly không đổi" : ""));
Log($"File: {Path.GetFullPath(outPath)} ({new FileInfo(outPath).Length / 1024.0 / 1024.0:F1} MB)");
if (g.CompileErrors.Count > 0)
    Log("Assembly có lỗi compile (bản đồ ở đó có thể thiếu cạnh): " + string.Join(", ", g.CompileErrors.Select(x => $"{x.Key}={x.Value}")));
foreach (var n in u.Notes) Log("Ghi chú: " + n);
return 0;

static string? FindGitRoot(string dir)
{
    for (var d = new DirectoryInfo(dir); d != null; d = d.Parent)
        if (Directory.Exists(Path.Combine(d.FullName, ".git")) || File.Exists(Path.Combine(d.FullName, ".git"))) return d.FullName;
    return null;
}
