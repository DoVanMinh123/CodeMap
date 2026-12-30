using System.Collections.Concurrent;
using System.Xml.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

namespace CodeMap;

/// <summary>One Unity-generated .csproj, read as plain XML (no MSBuild evaluation).</summary>
sealed class CsProj
{
    public required string FileName { get; init; }
    public required string AssemblyName { get; init; }
    public List<string> Sources { get; } = new();
    public List<string> References { get; } = new();
    public List<string> ProjectRefs { get; } = new();   // csproj file names
    public List<string> Defines { get; } = new();
    public string LangVersion { get; set; } = "";
    public bool Unsafe { get; set; }

    /// <summary>A path written in a csproj, usable on this system (macOS: "Assets\X.cs" → "Assets/X.cs").</summary>
    static string Local(string p) => System.IO.Path.DirectorySeparatorChar == '/' ? p.Replace('\\', '/') : p;

    public static CsProj Load(string path)
    {
        var doc = XDocument.Load(path);
        var dir = System.IO.Path.GetDirectoryName(path)!;
        var declared = doc.Descendants().FirstOrDefault(e => e.Name.LocalName == "AssemblyName")?.Value.Trim();
        var p = new CsProj
        {
            FileName = System.IO.Path.GetFileName(path),
            AssemblyName = string.IsNullOrEmpty(declared) ? System.IO.Path.GetFileNameWithoutExtension(path) : declared,
        };

        // Prefer the Debug property group (Unity puts Editor defines there); fall back to any.
        var groups = doc.Descendants().Where(e => e.Name.LocalName == "PropertyGroup").ToList();
        var debug = groups.FirstOrDefault(g => (g.Attribute("Condition")?.Value ?? "").Contains("Debug"));
        string? Prop(string name) =>
            (debug?.Elements().FirstOrDefault(e => e.Name.LocalName == name)
             ?? groups.SelectMany(g => g.Elements()).FirstOrDefault(e => e.Name.LocalName == name))?.Value.Trim();

        p.LangVersion = Prop("LangVersion") ?? "";
        p.Unsafe = string.Equals(Prop("AllowUnsafeBlocks"), "true", StringComparison.OrdinalIgnoreCase);
        p.Defines.AddRange((Prop("DefineConstants") ?? "").Split(';', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries));

        foreach (var e in doc.Descendants())
        {
            var inc = e.Attribute("Include")?.Value;
            switch (e.Name.LocalName)
            {
                case "Compile" when inc != null:
                    p.Sources.Add(System.IO.Path.GetFullPath(System.IO.Path.Combine(dir, Local(inc))));
                    break;
                case "Reference":
                    var hint = e.Elements().FirstOrDefault(x => x.Name.LocalName == "HintPath")?.Value.Trim();
                    if (!string.IsNullOrEmpty(hint)) hint = Local(hint);
                    if (!string.IsNullOrEmpty(hint))
                        p.References.Add(System.IO.Path.IsPathRooted(hint) ? hint : System.IO.Path.GetFullPath(System.IO.Path.Combine(dir, hint)));
                    break;
                case "ProjectReference" when inc != null:
                    p.ProjectRefs.Add(System.IO.Path.GetFileName(inc.Replace('\\', '/')));
                    break;
            }
        }
        return p;
    }
}

/// <summary>Builds Roslyn compilations for the Unity project, in dependency order.</summary>
sealed class UnityCompilations
{
    public required string ProjectDir { get; init; }
    public List<CsProj> All { get; } = new();
    /// <summary>Projects with at least one source file in the user's project (not Library/PackageCache).</summary>
    public List<CsProj> Indexed { get; } = new();
    public Dictionary<string, CSharpCompilation> ByFile { get; } = new();
    /// <summary>Assembly name → hash of what its part of the map depends on: the csproj, each source file (path, size,
    /// last write), the indexer (salt) and the fingerprints of the project assemblies it references. Same hash as
    /// the previous map → that assembly's nodes and edges can be reused instead of walked again.</summary>
    public Dictionary<string, string> Fingerprints { get; } = new(StringComparer.Ordinal);
    public string Salt { get; init; } = "";
    public List<string> Notes { get; } = new();

    readonly ConcurrentDictionary<string, MetadataReference> _metaCache = new(StringComparer.OrdinalIgnoreCase);

    public bool IsUserSource(string fullPath)
    {
        var rel = System.IO.Path.GetRelativePath(ProjectDir, fullPath).Replace('\\', '/');
        return !rel.StartsWith("..") && !rel.StartsWith("Library/") && !rel.StartsWith("Temp/");
    }

    public static UnityCompilations Load(string projectDir, string salt = "")
    {
        var u = new UnityCompilations { ProjectDir = System.IO.Path.GetFullPath(projectDir), Salt = salt };
        foreach (var f in Directory.GetFiles(u.ProjectDir, "*.csproj"))
        {
            try { u.All.Add(CsProj.Load(f)); }
            catch (Exception ex) { u.Notes.Add($"Không đọc được {System.IO.Path.GetFileName(f)}: {ex.Message}"); }
        }
        u.Indexed.AddRange(u.All.Where(p => p.Sources.Any(u.IsUserSource)));
        u.CheckNewFiles();
        return u;
    }

    /// <summary>.cs files under Assets/ that Unity would compile but no csproj lists: the csproj files are
    /// older than the code, so those files are missing from the map. Only reported, not guessed into an assembly.</summary>
    void CheckNewFiles()
    {
        var listed = new HashSet<string>(All.SelectMany(p => p.Sources), StringComparer.OrdinalIgnoreCase);
        var assets = System.IO.Path.Combine(ProjectDir, "Assets");
        if (!Directory.Exists(assets)) return;
        var unlisted = new List<string>();
        var stack = new Stack<string>();
        stack.Push(assets);
        while (stack.Count > 0)
        {
            var dir = stack.Pop();
            foreach (var d in Directory.EnumerateDirectories(dir))
            {
                var name = System.IO.Path.GetFileName(d);
                // Unity ignores hidden folders, folders ending in '~' and 'cvs'.
                if (name.StartsWith('.') || name.EndsWith('~') || name.Equals("cvs", StringComparison.OrdinalIgnoreCase)) continue;
                stack.Push(d);
            }
            foreach (var f in Directory.EnumerateFiles(dir, "*.cs"))
                if (!System.IO.Path.GetFileName(f).StartsWith('.') && !listed.Contains(System.IO.Path.GetFullPath(f)))
                    unlisted.Add(System.IO.Path.GetRelativePath(ProjectDir, f).Replace('\\', '/'));
        }
        if (unlisted.Count == 0) return;
        unlisted.Sort(StringComparer.Ordinal);
        Notes.Add($"{unlisted.Count} file .cs chưa có trong csproj nào nên KHÔNG có trong bản đồ (csproj cũ hơn code: mở Unity hoặc " +
                  "Preferences > External Tools > Regenerate project files). Ví dụ: " + string.Join(", ", unlisted.Take(5)));
    }

    MetadataReference Meta(string path) => _metaCache.GetOrAdd(path, p => MetadataReference.CreateFromFile(p));

    readonly Dictionary<string, string> _stamps = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Size and last write time of a file ("missing" when absent), read once per build.</summary>
    string FileStamp(string path)
    {
        if (!_stamps.TryGetValue(path, out var s))
        {
            var fi = new FileInfo(path);
            _stamps[path] = s = fi.Exists ? $"{fi.Length}|{fi.LastWriteTimeUtc.Ticks}" : "missing";
        }
        return s;
    }

    public void Build(Action<string> log)
    {
        var byName = All.ToDictionary(p => p.FileName, StringComparer.OrdinalIgnoreCase);
        var indexedNames = new HashSet<string>(Indexed.Select(p => p.FileName), StringComparer.OrdinalIgnoreCase);
        var scriptAssemblies = System.IO.Path.Combine(ProjectDir, "Library", "ScriptAssemblies");
        var order = new List<CsProj>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        void Visit(CsProj p, HashSet<string> stack)
        {
            if (seen.Contains(p.FileName) || !stack.Add(p.FileName)) return;
            foreach (var r in p.ProjectRefs)
                if (indexedNames.Contains(r) && byName.TryGetValue(r, out var dep)) Visit(dep, stack);
            seen.Add(p.FileName);
            order.Add(p);
        }
        foreach (var p in Indexed) Visit(p, new HashSet<string>(StringComparer.OrdinalIgnoreCase));

        var fpByFile = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var p in order)
        {
            var sb = new System.Text.StringBuilder(Salt).Append('\n');
            try { sb.Append(Convert.ToHexString(System.Security.Cryptography.SHA1.HashData(File.ReadAllBytes(System.IO.Path.Combine(ProjectDir, p.FileName))))); }
            catch (IOException) { sb.Append("no-csproj"); }
            foreach (var f in p.Sources.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
            {
                var fi = new FileInfo(f);
                sb.Append('\n').Append(f).Append('|').Append(fi.Exists ? $"{fi.Length}|{fi.LastWriteTimeUtc.Ticks}" : "missing");
            }
            foreach (var r in p.ProjectRefs.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
            {
                sb.Append("\nref ").Append(r).Append('|');
                if (fpByFile.TryGetValue(r, out var depFp)) { sb.Append(depFp); continue; }
                // a project assembly with no source of the project (package): its compiled DLL stands for it
                var depName = byName.TryGetValue(r, out var dp) ? dp.AssemblyName : System.IO.Path.GetFileNameWithoutExtension(r);
                sb.Append(FileStamp(System.IO.Path.Combine(scriptAssemblies, depName + ".dll")));
            }
            // DLLs (Unity, packages, plugins): one replaced without a csproj change still changes how code binds
            foreach (var r in p.References.OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
                sb.Append("\ndll ").Append(r).Append('|').Append(FileStamp(r));
            var fp = Convert.ToHexString(System.Security.Cryptography.SHA1.HashData(System.Text.Encoding.UTF8.GetBytes(sb.ToString())));
            fpByFile[p.FileName] = fp;
            Fingerprints[p.AssemblyName] = fp;
        }

        foreach (var p in order)
        {
            var t0 = DateTime.UtcNow;
            var langVersion = LanguageVersion.Default;
            if (!string.IsNullOrEmpty(p.LangVersion) && LanguageVersionFacts.TryParse(p.LangVersion, out var lv)) langVersion = lv;
            var parse = new CSharpParseOptions(langVersion, DocumentationMode.None, SourceCodeKind.Regular, p.Defines);

            var files = p.Sources.Where(File.Exists).ToList();
            var missing = p.Sources.Count - files.Count;
            if (missing > 0) Notes.Add($"{p.FileName}: {missing} file trong csproj không còn trên đĩa (csproj cũ?)");
            var trees = new SyntaxTree[files.Count];
            Parallel.For(0, files.Count, i =>
                trees[i] = CSharpSyntaxTree.ParseText(File.ReadAllText(files[i]), parse, files[i]));

            var refs = new List<MetadataReference>();
            foreach (var r in p.References)
                if (File.Exists(r)) refs.Add(Meta(r));
            int missingRefs = 0;
            foreach (var pr in p.ProjectRefs)
            {
                if (ByFile.TryGetValue(pr, out var depComp)) { refs.Add(depComp.ToMetadataReference()); continue; }
                var depName = byName.TryGetValue(pr, out var dp) ? dp.AssemblyName : System.IO.Path.GetFileNameWithoutExtension(pr);
                var dll = System.IO.Path.Combine(scriptAssemblies, depName + ".dll");
                if (File.Exists(dll)) refs.Add(Meta(dll)); else missingRefs++;
            }
            if (missingRefs > 0) Notes.Add($"{p.FileName}: thiếu {missingRefs} assembly tham chiếu (Library/ScriptAssemblies cũ?)");

            var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary,
                allowUnsafe: p.Unsafe, concurrentBuild: true,
                metadataImportOptions: MetadataImportOptions.Public);
            ByFile[p.FileName] = CSharpCompilation.Create(p.AssemblyName, trees, refs, options);
            log($"  compilation {p.AssemblyName}: {files.Count} file, {(DateTime.UtcNow - t0).TotalSeconds:F1}s");

            // The csproj is generated for the Editor on the current build target, so code under
            // `#if UNITY_IOS`, `#if !UNITY_EDITOR`, ... is invisible to it. Re-parse player variants,
            // but only walk the files whose preprocessor directives mention a platform.
            if (p.AssemblyName.Contains("Editor", StringComparison.OrdinalIgnoreCase)) continue;
            var platformFiles = trees.Where(t => PlatformIf.IsMatch(t.GetText().ToString())).Select(t => t.FilePath).ToHashSet();
            if (platformFiles.Count == 0) continue;
            foreach (var (label, defines) in PlayerVariants(p.Defines))
            {
                var vparse = parse.WithPreprocessorSymbols(defines);
                var vtrees = trees.Select(t => CSharpSyntaxTree.ParseText(t.GetText(), vparse, t.FilePath)).ToArray();
                Variants.Add(new Variant(label, CSharpCompilation.Create(p.AssemblyName, vtrees, refs, options), platformFiles));
            }
        }
    }

    public sealed record Variant(string Label, CSharpCompilation Compilation, HashSet<string> FilesToWalk);
    public List<Variant> Variants { get; } = new();

    static readonly System.Text.RegularExpressions.Regex PlatformIf = new(
        @"^\s*#(el)?if\b.*\b(UNITY_EDITOR\w*|UNITY_IOS|UNITY_IPHONE|UNITY_ANDROID|PLATFORM_\w+|UNITY_STANDALONE\w*|UNITY_WEBGL)\b",
        System.Text.RegularExpressions.RegexOptions.Multiline | System.Text.RegularExpressions.RegexOptions.Compiled);

    static IEnumerable<(string Label, string[] Defines)> PlayerVariants(List<string> editorDefines)
    {
        bool IsEditor(string d) => d.StartsWith("UNITY_EDITOR", StringComparison.Ordinal);
        bool IsAndroid(string d) => d is "UNITY_ANDROID" or "PLATFORM_ANDROID" or "UNITY_ANDROID_API" ||
                                    d.StartsWith("UNITY_ANDROID_", StringComparison.Ordinal);
        bool IsIos(string d) => d is "UNITY_IOS" or "UNITY_IPHONE" or "PLATFORM_IOS" || d.StartsWith("UNITY_IOS_", StringComparison.Ordinal);
        var player = editorDefines.Where(d => !IsEditor(d)).ToList();
        // Both variants whatever the Editor's current build target is (Android or iOS).
        yield return ("android-player", player.Where(d => !IsIos(d)).Concat(new[] { "UNITY_ANDROID", "PLATFORM_ANDROID" }).Distinct().ToArray());
        yield return ("ios-player", player.Where(d => !IsAndroid(d)).Concat(new[] { "UNITY_IOS", "UNITY_IPHONE", "PLATFORM_IOS" }).Distinct().ToArray());
    }
}
