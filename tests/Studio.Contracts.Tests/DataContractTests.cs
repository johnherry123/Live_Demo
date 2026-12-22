using System.Text.Json.Nodes;
using Studio.Contracts.Avpkg;
using Studio.Contracts.Database;
using Studio.Contracts.Llm;
using Studio.Contracts.Preview;
using Xunit;

namespace Studio.Contracts.Tests;

public class DataContractTests
{
    private static JsonNode Manifest() => TestEnv.FixtureNode("manifest.valid.json");

    // ------------------------------------------------------------ manifest
    [Fact]
    public void Manifest_fixture_roundtrips_and_matches_schema()
    {
        var json = Manifest().ToJsonString();
        Assert.True(TestEnv.IsValid("avpkg-manifest.schema.json", json));
        var m = AvatarManifest.Parse(json);
        Assert.Equal("shopee_vn_882910", m.BoundShopId);
        Assert.Equal(625, m.States.SpeakingNormal.FrameCount);
        var back = m.ToJson();
        Assert.Equal(TestEnv.Canon(json), TestEnv.Canon(back));
        Assert.True(TestEnv.IsValid("avpkg-manifest.schema.json", back));
    }

    public static IEnumerable<object[]> StructuralViolations() => new[]
    {
        Case("bad_shop_id", d => d["bound_shop_id"] = "shop_882910"),
        Case("wrong_resolution", d => d["resolution"] = new JsonArray(720, 1280)),
        Case("fps_30", d => d["fps"] = 30),
        Case("missing_speaking_state", d => d["states"]!.AsObject().Remove("SPEAKING_NORMAL")),
        Case("path_traversal", d => d["states"]!["IDLE_LISTENING"]!["frames_bin"] = "../../etc/passwd"),
        Case("absolute_path", d => d["states"]!["IDLE_LISTENING"]!["bboxes_npy"] = "C:/x.npy"),
        Case("short_clip", d => d["states"]!["IDLE_LISTENING"]!["frame_count"] = 10),
        Case("bad_face_hash", d => d["face_hash"] = "xyz"),
        Case("unknown_field", d => d["extra_field"] = 1),
        Case("unknown_engine", d => d["supported_engines"] = new JsonArray("wav2lip")),
    };

    public static IEnumerable<object[]> CrossFieldViolations() => new[]
    {
        Case("musetalk_without_vae", d => d["states"]!["SPEAKING_NORMAL"]!.AsObject().Remove("vae_latents")),
        Case("ditto_without_motion", d => d["states"]!["IDLE_LISTENING"]!.AsObject().Remove("motion_npz")),
        Case("integrity_missing_file", d => d["integrity"]!["files"]!.AsObject().Remove("frames/idle_rgba.bin")),
        Case("facemesh_gate_failed", d => d["facemesh_gate"]!["passed"] = false),
        Case("crossfade_too_big", d =>
        {
            d["states"]!["IDLE_LISTENING"]!["frame_count"] = 50;
            d["states"]!["IDLE_LISTENING"]!["crossfade_frames"] = 25;
        }),
    };

    private static object[] Case(string name, Action<JsonNode> mutate) => new object[] { name, mutate };

    [Theory, MemberData(nameof(StructuralViolations))]
    public void Manifest_structural_violations_rejected_by_schema_and_csharp(string name, Action<JsonNode> mutate)
    {
        _ = name;
        var d = Manifest();
        mutate(d);
        Assert.False(TestEnv.IsValid("avpkg-manifest.schema.json", d));
        Assert.Throws<ContractViolationException>(() => AvatarManifest.Parse(d.ToJsonString()));
    }

    [Theory, MemberData(nameof(CrossFieldViolations))]
    public void Manifest_cross_field_rules_enforced(string name, Action<JsonNode> mutate)
    {
        _ = name;
        var d = Manifest();
        mutate(d);
        Assert.Throws<ContractViolationException>(() => AvatarManifest.Parse(d.ToJsonString()));
    }

    [Fact]
    public void Missing_pointing_cta_falls_back_to_speaking()
    {
        var d = Manifest();
        d["states"]!.AsObject().Remove("POINTING_CTA");
        var m = AvatarManifest.Parse(d.ToJsonString());
        Assert.Same(m.States.SpeakingNormal, m.ClipFor(AvatarState.PointingCta));
    }

    // ------------------------------------------------------------ db json columns
    private static JsonNode Db(string key) => TestEnv.FixtureNode("db/json_columns.valid.json")[key]!;

    [Fact]
    public void Json_column_fixtures_match_schemas_and_roundtrip()
    {
        var aliases = Db("aliases").ToJsonString();
        Assert.True(TestEnv.IsValid("db/aliases.schema.json", aliases));
        Assert.Equal(3, AliasesColumn.Parse(aliases).Count);
        Assert.Equal(TestEnv.Canon(aliases), TestEnv.Canon(AliasesColumn.ToJson(AliasesColumn.Parse(aliases))));

        var vs = Db("variants_stock").ToJsonString();
        Assert.True(TestEnv.IsValid("db/variants-stock.schema.json", vs));
        var stock = VariantsStock.Parse(vs);
        Assert.Equal(5, stock.StockOf("ghi tàn", "XL"));
        Assert.Equal(0, stock.StockOf("Đen", "XL"));
        Assert.Equal(TestEnv.Canon(vs), TestEnv.Canon(stock.ToJson()));

        var sr = Db("size_rules").ToJsonString();
        Assert.True(TestEnv.IsValid("db/size-rules.schema.json", sr));
        var rules = SizeRules.Parse(sr);
        Assert.Equal(SizeTieBreak.LargerSize, rules.TieBreak);
        Assert.Equal(TestEnv.Canon(sr), TestEnv.Canon(rules.ToJson()));

        var bm = Db("broll_map").ToJsonString();
        Assert.True(TestEnv.IsValid("db/broll-map.schema.json", bm));
        var broll = BrollMap.Parse(bm);
        Assert.Equal("assets/sku_03/ghitan_closeup.mp4", broll.Find("ghi_tan")!.MediaPath);
        Assert.Equal(TestEnv.Canon(bm), TestEnv.Canon(broll.ToJson()));
    }

    [Fact]
    public void Json_column_semantic_violations_rejected()
    {
        var neg = Db("variants_stock"); neg["variants"]![0]!["stock"] = -1;
        Assert.False(TestEnv.IsValid("db/variants-stock.schema.json", neg));
        Assert.Throws<ContractViolationException>(() => VariantsStock.Parse(neg.ToJsonString()));

        var unknownSize = Db("size_rules"); unknownSize["rules"]![0]!["size"] = "XXXL";
        Assert.Throws<ContractViolationException>(() => SizeRules.Parse(unknownSize.ToJsonString()));

        var inverted = Db("size_rules"); inverted["rules"]![0]!["height_cm"] = new JsonObject { ["min"] = 180, ["max"] = 170 };
        Assert.Throws<ContractViolationException>(() => SizeRules.Parse(inverted.ToJsonString()));

        Assert.Throws<ContractViolationException>(() => AliasesColumn.Parse("[\"a\",\"a\"]"));
        Assert.Throws<ContractViolationException>(() => BrollMap.Parse("{\"entries\":[{\"key\":\"BAD KEY\",\"media_path\":\"x\",\"media_type\":\"VIDEO\"}]}"));
        Assert.Throws<ContractViolationException>(() => BrollMap.Parse("{\"entries\":[],\"extra\":1}"));
    }

    // ------------------------------------------------------------ llm
    [Fact]
    public void Sales_reply_fixtures_match_schema_and_parse()
    {
        foreach (var n in TestEnv.FixtureNode("llm/sales_reply.valid.json").AsArray())
        {
            var json = n!.ToJsonString();
            Assert.True(TestEnv.IsValid("llm-sales-reply.schema.json", json));
            var r = SalesReply.Parse(json);
            Assert.Equal(TestEnv.Canon(json), TestEnv.Canon(Json.ContractJson.Serialize(r)));
        }
        var p0 = SalesReply.Parse(TestEnv.FixtureNode("llm/sales_reply.valid.json")[0]!.ToJsonString());
        Assert.Equal(FillerWavId.CheckSize01, p0.FillerWavId);
        Assert.Equal(PriorityTier.P0, p0.Priority);
    }

    [Fact]
    public void Sales_reply_limits_enforced()
    {
        var bad = TestEnv.FixtureNode("llm/sales_reply.valid.json")[0]!.DeepClone();
        bad["shopee_chat_reply"] = new string('x', 141);
        Assert.False(TestEnv.IsValid("llm-sales-reply.schema.json", bad));
        Assert.Throws<ContractViolationException>(() => SalesReply.Parse(bad.ToJsonString()));

        var badFiller = TestEnv.FixtureNode("llm/sales_reply.valid.json")[0]!.DeepClone();
        badFiller["filler_wav_id"] = "filler_hack";
        Assert.False(TestEnv.IsValid("llm-sales-reply.schema.json", badFiller));
        Assert.Throws<ContractViolationException>(() => SalesReply.Parse(badFiller.ToJsonString()));
    }

    // ------------------------------------------------------------ preview shm
    [Fact]
    public void Preview_header_matches_python_golden_bytes()
    {
        var raw = new PreviewHeader(Width: 4, Height: 2, SlotCount: 2, FrameSeq: 3, FramePtsMs: 120, LatestSlot: 1).Pack();
        Assert.Equal(
            "41565056" + "01000000" + "04000000" + "02000000" + "01000000" + "10000000" + "02000000" + "00000000" +
            "2000000000000000" + "0300000000000000" + "7800000000000000" + "01000000" + "00000000",
            Convert.ToHexString(raw).ToLowerInvariant());
    }

    [Fact]
    public void Preview_header_roundtrip_and_layout()
    {
        var h = new PreviewHeader(360, 640, 2, FrameSeq: 7, FramePtsMs: 280, LatestSlot: 1);
        Assert.Equal(h, PreviewHeader.Unpack(h.Pack()));
        Assert.Equal(64UL + 360 * 4 * 640, h.SlotOffset(1));
        Assert.Equal(64UL + 2UL * 360 * 4 * 640, h.TotalSize);
        Assert.Throws<InvalidDataException>(() => PreviewHeader.Unpack(new byte[64]));
        Assert.Equal("avlive_preview_shopee_vn_1", PreviewHeader.ShmName("shopee_vn_1"));
    }

    // ------------------------------------------------------------ enums
    [Fact]
    public void Every_enum_member_has_a_unique_wire_value()
    {
        var enums = typeof(PriorityTier).Assembly.GetTypes().Where(t => t.IsEnum && t.Namespace == "Studio.Contracts");
        foreach (var e in enums)
        {
            var wires = Enum.GetValues(e).Cast<object>().Select(v =>
                (string)typeof(Json.Wire).GetMethod("Of")!.MakeGenericMethod(e).Invoke(null, new[] { v })!).ToList();
            Assert.Equal(wires.Count, wires.Distinct().Count());
        }
    }
}
