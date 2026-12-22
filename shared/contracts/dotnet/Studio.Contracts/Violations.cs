using System.Text.RegularExpressions;

namespace Studio.Contracts;

/// <summary>Bộ kiểm tra ràng buộc tái sử dụng, phản chiếu các ràng buộc trong JSON Schema.</summary>
public sealed class Violations
{
    private readonly List<string> _errors;
    private readonly string _prefix;

    public Violations(string prefix = "") : this(new List<string>(), prefix) { }

    private Violations(List<string> shared, string prefix)
    {
        _errors = shared;
        _prefix = prefix;
    }
    public IReadOnlyList<string> Errors => _errors;
    public bool IsValid => _errors.Count == 0;

    /// <summary>Tạo bộ kiểm tra con (cùng danh sách lỗi) với tiền tố tên trường lồng nhau.</summary>
    public Violations Scope(string name) => new(_errors, Join(name));

    private string Join(string name) => _prefix.Length == 0 ? name : $"{_prefix}.{name}";

    public void Add(string field, string message) => _errors.Add($"{Join(field)}: {message}");

    public void That(bool condition, string field, string message)
    {
        if (!condition) Add(field, message);
    }

    public void Pattern(string? value, Regex regex, string field)
    {
        if (value is null || !regex.IsMatch(value)) Add(field, $"không khớp mẫu {regex}");
    }

    public void Text(string? value, string field, int min = 1, int max = int.MaxValue)
    {
        if (value is null) { Add(field, "bắt buộc"); return; }
        if (value.Length < min || value.Length > max) Add(field, $"độ dài phải trong [{min}, {max}] (hiện {value.Length})");
    }

    public void OptText(string? value, string field, int min = 1, int max = int.MaxValue)
    {
        if (value is not null) Text(value, field, min, max);
    }

    public void Range(double value, string field, double min, double max)
    {
        if (double.IsNaN(value) || value < min || value > max) Add(field, $"phải trong [{min}, {max}] (hiện {value})");
    }

    public void ThrowIfInvalid(string contractName)
    {
        if (!IsValid) throw new ContractViolationException(contractName, _errors);
    }
}

/// <summary>Regex dùng chung — phải giữ đồng bộ với schemas/*.json và avlive_contracts.</summary>
public static class Patterns
{
    public static readonly Regex Uuid = new("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex TraceId = new(@"^[A-Za-z0-9_\-]{1,64}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex ShopUid = new("^shopee_vn_[0-9]+$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex Sha256Hex = new("^[0-9a-f]{64}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex AvatarId = new("^[a-z][a-z0-9_]{2,63}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex SentenceId = new(@"^[A-Za-z0-9_\-:.]{1,64}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex RtmpUrl = new(@"^rtmps?://[^\s/]+(/[^\s]*)?$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex FillerId = new("^[a-z][a-z0-9_]*$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex ShmName = new(@"^[A-Za-z0-9_.\-]{1,128}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
    public static readonly Regex AssetKey = new("^[a-z0-9_]{1,64}$", RegexOptions.Compiled | RegexOptions.CultureInvariant);

    /// <summary>Đường dẫn tương đối an toàn: không bắt đầu bằng '/', không ổ đĩa, không '..', không '\'.</summary>
    public static readonly Regex RelativePath = new(@"^(?!/)(?![A-Za-z]:)(?!.*\.\.)[^\\]+$", RegexOptions.Compiled | RegexOptions.CultureInvariant);
}

/// <summary>Dữ liệu vi phạm hợp đồng (sai schema, sai ràng buộc liên trường, sai phiên bản...).</summary>
public sealed class ContractViolationException : Exception
{
    public string ContractName { get; }
    public IReadOnlyList<string> Errors { get; }

    public ContractViolationException(string contractName, IReadOnlyList<string> errors, Exception? inner = null)
        : base($"{contractName}: {string.Join("; ", errors)}", inner)
    {
        ContractName = contractName;
        Errors = errors;
    }
}
