using System.Runtime.CompilerServices;
using System.Text.Json.Nodes;
using Studio.Contracts.Ipc;
using Xunit;

namespace Studio.Contracts.Tests;

public class IpcContractTests
{
    private const string Schema = "ipc.schema.json";

    public static IEnumerable<object[]> Commands() =>
        TestEnv.FixtureNode("ipc/commands.valid.json").AsArray().Select(n => new object[] { n!["command"]!.GetValue<string>(), n.ToJsonString() });

    public static IEnumerable<object[]> Events() =>
        TestEnv.FixtureNode("ipc/events.valid.json").AsArray().Select((n, i) => new object[] { $"{n!["event"]!.GetValue<string>()}-{i}", n.ToJsonString() });

    public static IEnumerable<object[]> Invalid() =>
        TestEnv.FixtureNode("ipc/messages.invalid.json").AsArray()
            .Select(n => new object[] { n!["name"]!.GetValue<string>(), n["direction"]!.GetValue<string>(), n["message"]!.ToJsonString() });

    [Theory, MemberData(nameof(Commands))]
    public void Command_fixture_roundtrips_and_matches_schema(string name, string json)
    {
        _ = name;
        Assert.True(TestEnv.IsValid(Schema, json), "fixture không khớp schema");
        var msg = IpcSerializer.DeserializeCommand(json);
        var back = IpcSerializer.Serialize(msg);
        Assert.Equal(TestEnv.Canon(json), TestEnv.Canon(back));
        Assert.True(TestEnv.IsValid(Schema, back), "JSON do C# sinh ra không khớp schema");
        Assert.IsType(msg.GetType(), IpcSerializer.DeserializeAny(json));
    }

    [Theory, MemberData(nameof(Events))]
    public void Event_fixture_roundtrips_and_matches_schema(string name, string json)
    {
        _ = name;
        Assert.True(TestEnv.IsValid(Schema, json));
        var msg = IpcSerializer.DeserializeEvent(json);
        var back = IpcSerializer.Serialize(msg);
        Assert.Equal(TestEnv.Canon(json), TestEnv.Canon(back));
        Assert.True(TestEnv.IsValid(Schema, back));
    }

    [Theory, MemberData(nameof(Invalid))]
    public void Invalid_messages_rejected_by_schema_and_by_csharp(string name, string direction, string json)
    {
        _ = name;
        Assert.False(TestEnv.IsValid(Schema, json), "schema lẽ ra phải từ chối");
        if (direction == "command")
            Assert.Throws<ContractViolationException>(() => IpcSerializer.DeserializeCommand(json));
        else
            Assert.Throws<ContractViolationException>(() => IpcSerializer.DeserializeEvent(json));
    }

    [Fact]
    public void Every_registered_type_reports_its_own_discriminator()
    {
        foreach (var (key, type) in IpcCommandConverter.Registry)
            Assert.Equal(key, ((IpcCommand)RuntimeHelpers.GetUninitializedObject(type)).Command);
        foreach (var (key, type) in IpcEventConverter.Registry)
            Assert.Equal(key, ((IpcEvent)RuntimeHelpers.GetUninitializedObject(type)).Event);
    }

    [Fact]
    public void Registry_covers_every_fixture_type()
    {
        var cmd = TestEnv.FixtureNode("ipc/commands.valid.json").AsArray().Select(n => n!["command"]!.GetValue<string>()).ToHashSet();
        Assert.True(cmd.SetEquals(IpcCommandConverter.Registry.Keys));
        var ev = TestEnv.FixtureNode("ipc/events.valid.json").AsArray().Select(n => n!["event"]!.GetValue<string>()).ToHashSet();
        Assert.True(ev.SetEquals(IpcEventConverter.Registry.Keys));
    }

    [Fact]
    public void Discriminator_may_appear_anywhere_in_the_object()
    {
        // Python (pydantic) ghi header trước; converter không được phụ thuộc thứ tự.
        const string json = """
            {"grace_ms":100,"sent_at_ms":5,"msg_id":"00000000-0000-4000-8000-000000000099","protocol_version":"1.0","command":"SHUTDOWN"}
            """;
        Assert.Equal(100, Assert.IsType<ShutdownCommand>(IpcSerializer.DeserializeCommand(json)).GraceMs);
    }

    [Fact]
    public void Built_in_code_commands_serialize_to_schema_valid_json()
    {
        var cmd = new EnqueueInterruptSpeechCommand
        {
            TraceId = "cmt_20261222_00001",
            Priority = InterruptPriority.P1,
            TtsTextNormalized = "Dạ miễn phí vận chuyển nha cả nhà!",
            AvatarState = AvatarState.SpeakingNormal,
            SceneOverlay = new SceneOverlay { ShowSizeChart = false, ActivePinIndex = 2 },
        };
        var json = IpcSerializer.Serialize(cmd);
        Assert.True(TestEnv.IsValid(Schema, json));
        Assert.DoesNotContain("filler_wav_id", json);   // null bị bỏ hẳn
        Assert.Contains("Dạ miễn phí", json);            // không escape tiếng Việt
        Assert.Equal("SPEAKING_NORMAL", JsonNode.Parse(json)!["avatar_state"]!.GetValue<string>());
    }

    [Fact]
    public void Serializer_refuses_to_emit_invalid_messages()
    {
        var noTrace = new EnqueueInterruptSpeechCommand
        {
            Priority = InterruptPriority.P0, TtsTextNormalized = "x", AvatarState = AvatarState.IdleListening,
            SceneOverlay = new SceneOverlay { ShowSizeChart = false },
        };
        var ex = Assert.Throws<ContractViolationException>(() => IpcSerializer.Serialize(noTrace));
        Assert.Contains(ex.Errors, e => e.StartsWith("trace_id"));

        var tooLong = noTrace with { TraceId = "t1", TtsTextNormalized = new string('a', 801) };
        Assert.Throws<ContractViolationException>(() => IpcSerializer.Serialize(tooLong));

        var badBitrate = new StartBroadcastCommand
        {
            RtmpUrl = "rtmp://x/live", StreamKey = "k", Video = VideoSettings.Default with { BitrateKbps = 9000 },
            Audio = AudioSettings.Default, Bgm = new BgmSettings { GainDb = -26 }, Reconnect = ReconnectPolicy.Default,
        };
        Assert.Throws<ContractViolationException>(() => IpcSerializer.Serialize(badBitrate));
        Assert.Throws<ContractViolationException>(() => IpcSerializer.Serialize(new SetBgmCommand { GainDb = -3 }));
        Assert.Throws<ContractViolationException>(() => IpcSerializer.Serialize(new PingCommand { ProtocolVersion = "9.9" }));
    }

    [Fact]
    public void Secrets_are_masked_in_log_strings()
    {
        var start = (StartBroadcastCommand)IpcSerializer.DeserializeCommand(
            TestEnv.FixtureNode("ipc/commands.valid.json").AsArray().First(n => n!["command"]!.GetValue<string>() == "START_BROADCAST")!.ToJsonString());
        var log = IpcSerializer.ToLogString(start);
        Assert.DoesNotContain("sk_live", log);
        Assert.Contains("\"stream_key\":\"***\"", log);
        var hs = IpcSerializer.DeserializeCommand(
            TestEnv.FixtureNode("ipc/commands.valid.json").AsArray().First(n => n!["command"]!.GetValue<string>() == "HANDSHAKE")!.ToJsonString());
        Assert.DoesNotContain("k3Jf9Q", IpcSerializer.ToLogString(hs));
    }

    [Fact]
    public void SRS_6_3_payload_is_accepted_once_header_is_added()
    {
        const string json = """
            {"protocol_version":"1.0","msg_id":"00000000-0000-4000-8000-0000000000f1","sent_at_ms":1,
             "command":"ENQUEUE_INTERRUPT_SPEECH","trace_id":"cmt_20261222_00918","priority":"P0",
             "filler_wav_id":"filler_check_size_01","tts_text_normalized":"Dạ anh Minh ...","avatar_state":"SPEAKING_NORMAL",
             "scene_overlay":{"active_pin_index":3,"broll_media_path":"assets/sku_03/ghitan_closeup.mp4","show_size_chart":true,
                              "price_badge_text":"599.000đ","highlight_viewer":"@anh_minh_89"}}
            """;
        var cmd = Assert.IsType<EnqueueInterruptSpeechCommand>(IpcSerializer.DeserializeCommand(json));
        Assert.Equal(3, cmd.SceneOverlay.ActivePinIndex);
        Assert.Equal("filler_check_size_01", cmd.FillerWavId);
    }
}
