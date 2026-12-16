using System.Text.Json;

namespace CodeMap;

/// <summary>Reuse of the previous code.json: assemblies whose fingerprint did not change are copied from it (their
/// nodes, the edges and string calls starting in them, their counters) instead of being walked again. Safe because
/// a fingerprint covers the assembly's files and every project assembly it references: whatever its edges point at
/// is unchanged too. Edges from changed assemblies into a reused one are found again by walking the changed one.</summary>
static class Previous
{
    /// <summary>code.json format; a different version in the old file means nothing is reused.</summary>
    public const int Version = 5;   // 3: test flag, assemblies; 4: handlesOrigin; 5: every line, receivers, read/write,
                                    //    accessor lines, partial type parts

    /// <summary>Optional 5th element of an edge: {ls: all lines (when more than one), rv: receivers, w: access}.</summary>
    public static void WriteExtra(System.Text.Json.Utf8JsonWriter w, EdgeInfo info)
    {
        if (info.Lines.Count < 2 && info.Recv.Count == 0 && info.Access == 0) return;
        w.WriteStartObject();
        if (info.Lines.Count > 1)
        {
            w.WriteStartArray("ls");
            foreach (var l in info.Lines) w.WriteNumberValue(l);
            w.WriteEndArray();
        }
        if (info.Recv.Count > 0)
        {
            w.WriteStartArray("rv");
            foreach (var r in info.Recv) w.WriteStringValue(r);
            w.WriteEndArray();
        }
        if (info.Access != 0) w.WriteNumber("w", info.Access);
        w.WriteEndObject();
    }

    static EdgeInfo ReadInfo(JsonElement e)
    {
        var info = new EdgeInfo();
        info.Add(e[3].GetInt32(), null, 0);
        if (e.GetArrayLength() > 4)
        {
            var x = e[4];
            if (x.TryGetProperty("ls", out var ls)) foreach (var l in ls.EnumerateArray()) info.Add(l.GetInt32(), null, 0);
            if (x.TryGetProperty("rv", out var rv)) foreach (var r in rv.EnumerateArray()) info.Add(0, r.GetString(), 0);
            if (x.TryGetProperty("w", out var acc)) info.Add(0, null, acc.GetInt32());
        }
        return info;
    }

    public static void Load(string path, GraphBuilder g, UnityCompilations u, string root, string project, Action<string> log)
    {
        using var fs = File.OpenRead(path);
        using var doc = JsonDocument.Parse(fs);
        var top = doc.RootElement;
        if (!top.TryGetProperty("version", out var v) || v.GetInt32() != Version) return;
        if (top.GetProperty("root").GetString() != root.Replace('\\', '/')) return;
        if (top.GetProperty("project").GetString() != Path.GetRelativePath(root, project).Replace('\\', '/')) return;
        if (!top.TryGetProperty("assemblies", out var asms)) return;

        var same = new HashSet<string>(StringComparer.Ordinal);
        var shares = new Dictionary<string, string[]>(StringComparer.Ordinal);
        foreach (var (asm, fp) in u.Fingerprints)
        {
            if (!asms.TryGetProperty(asm, out var a) || a.GetProperty("fp").GetString() != fp) continue;
            same.Add(asm);
            shares[asm] = a.TryGetProperty("shares", out var sh) ? sh.EnumerateArray().Select(x => x.GetString()!).ToArray() : Array.Empty<string>();
        }
        // assemblies sharing node ids are reused only together (else one's part of the shared nodes / edges is lost)
        for (var changed = true; changed;)
        {
            changed = false;
            foreach (var asm in same.ToList())
                if (shares[asm].Any(o => !same.Contains(o))) { same.Remove(asm); changed = true; }
        }
        foreach (var asm in same)
        {
            var a = asms.GetProperty(asm);
            g.Reused.Add(asm);
            var st = g.PerAssembly[asm] = new GraphBuilder.AsmStats
            {
                Unresolved = a.GetProperty("unresolved").GetInt64(),
                External = a.GetProperty("external").GetInt64(),
                Dynamic = a.GetProperty("dynamic").GetInt64(),
                Errors = a.GetProperty("errors").GetInt32(),
            };
            foreach (var x in a.GetProperty("variants").EnumerateObject()) st.Variants[x.Name] = x.Value.GetInt32();
            st.OldShares.AddRange(shares[asm]);
        }
        if (g.Reused.Count == 0) return;

        var ids = new HashSet<string>(StringComparer.Ordinal);
        foreach (var n in top.GetProperty("nodes").EnumerateArray())
        {
            var asm = n.GetProperty("a").GetString()!;
            if (!g.Reused.Contains(asm)) continue;
            string[] Arr(string key) => n.TryGetProperty(key, out var e) ? e.EnumerateArray().Select(x => x.GetString()!).ToArray() : Array.Empty<string>();
            var id = n.GetProperty("id").GetString()!;
            var parts = Arr("fp");
            g.DeclaredIn.GetOrAdd(id, _ => new System.Collections.Concurrent.ConcurrentDictionary<string, byte>(StringComparer.Ordinal))[asm] = 0;
            g.Nodes[id] = new Node(id, n.GetProperty("k").GetString()!, n.GetProperty("n").GetString()!,
                n.TryGetProperty("c", out var c) ? c.GetString() : null, asm, n.GetProperty("f").GetString()!,
                n.GetProperty("l").GetInt32(), n.GetProperty("le").GetInt32(), n.GetProperty("sl").GetInt32(),
                n.GetProperty("se").GetInt32(), Arr("fl"), parts.Length > 0 ? parts : null,
                n.TryGetProperty("ax", out var ax) ? ax.EnumerateArray().Select(x => x.GetInt32()).ToArray() : null,
                n.TryGetProperty("pr", out var pr)
                    ? pr.EnumerateArray().Select(x => new PartRange(x[0].GetString()!, x[1].GetInt32(), x[2].GetInt32(),
                                                                    x[3].GetInt32(), x[4].GetInt32())).ToArray()
                    : null);
            ids.Add(id);
        }
        int edges = 0, calls = 0;
        var handlesLine = new Dictionary<(string, string), JsonElement>();
        foreach (var e in top.GetProperty("edges").EnumerateArray())
        {
            var src = e[0].GetString()!;
            var kind = e[2].GetString()!;
            if (kind == "handles") { handlesLine[(src, e[1].GetString()!)] = e; continue; }  // below
            if (!ids.Contains(src)) continue;
            g.Edges[(src, e[1].GetString()!, kind)] = ReadInfo(e);
            edges++;
        }
        // handles edges: kept when an assembly whose code made them is reused (the handler may live elsewhere)
        if (top.TryGetProperty("handlesOrigin", out var origins))
            foreach (var h in origins.EnumerateArray())
            {
                var key = (h[0].GetString()!, h[1].GetString()!);
                var mine = h[2].EnumerateArray().Select(x => x.GetString()!).Where(g.Reused.Contains).ToList();
                if (mine.Count == 0 || !handlesLine.TryGetValue(key, out var line)) continue;
                g.Edges[(key.Item1, key.Item2, "handles")] = ReadInfo(line);
                var set = g.HandlesOrigin.GetOrAdd(key, _ => new System.Collections.Concurrent.ConcurrentDictionary<string, byte>(StringComparer.Ordinal));
                foreach (var a in mine) set[a] = 0;
                edges++;
            }
        foreach (var s in top.GetProperty("stringCalls").EnumerateArray())
        {
            var owner = s[0].GetString()!;
            if (!ids.Contains(owner)) continue;
            g.StringCalls[(owner, s[1].GetString()!, s[2].GetString()!, s[3].GetString()!)] = s[4].GetInt32();
            calls++;
        }
        log($"  dùng lại {g.Reused.Count}/{u.Fingerprints.Count} assembly không đổi từ bản đồ trước: {ids.Count:N0} nút, {edges:N0} cạnh, {calls:N0} gọi bằng chuỗi");
    }
}
