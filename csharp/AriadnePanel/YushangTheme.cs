using Terminal.Gui;
using Attribute = Terminal.Gui.Attribute;

namespace Yushang.Ariadne.Panel;

/// <summary>一套深色配色：不再是 Terminal.Gui 默认的蓝底灰框。</summary>
public static class YushangTheme
{
    public static readonly ColorScheme Base = new()
    {
        Normal = Attribute.Make(Color.Gray, Color.Black),
        Focus = Attribute.Make(Color.White, Color.Black),
        HotNormal = Attribute.Make(Color.BrightCyan, Color.Black),
        HotFocus = Attribute.Make(Color.BrightCyan, Color.Black),
        Disabled = Attribute.Make(Color.DarkGray, Color.Black),
    };

    public static readonly ColorScheme Bar = new()
    {
        Normal = Attribute.Make(Color.Black, Color.DarkGray),
        Focus = Attribute.Make(Color.Black, Color.Gray),
        HotNormal = Attribute.Make(Color.Black, Color.DarkGray),
        HotFocus = Attribute.Make(Color.Black, Color.Gray),
        Disabled = Attribute.Make(Color.DarkGray, Color.DarkGray),
    };

    public static readonly ColorScheme Input = new()
    {
        Normal = Attribute.Make(Color.Gray, Color.Black),
        Focus = Attribute.Make(Color.White, Color.DarkGray),
        HotNormal = Attribute.Make(Color.BrightGreen, Color.Black),
        HotFocus = Attribute.Make(Color.BrightGreen, Color.DarkGray),
        Disabled = Attribute.Make(Color.DarkGray, Color.Black),
    };

    public static readonly ColorScheme Pane = new()
    {
        Normal = Attribute.Make(Color.Gray, Color.Black),
        Focus = Attribute.Make(Color.Gray, Color.Black),
        HotNormal = Attribute.Make(Color.BrightCyan, Color.Black),
        HotFocus = Attribute.Make(Color.BrightCyan, Color.Black),
        Disabled = Attribute.Make(Color.DarkGray, Color.Black),
    };

    // 状态色：跟 DSH 面板一套
    public static Attribute Tone(string status) => status switch
    {
        "active" => Attribute.Make(Color.BrightGreen, Color.Black),
        "verified" => Attribute.Make(Color.Green, Color.Black),
        "blocked" => Attribute.Make(Color.BrightRed, Color.Black),
        "resolved" => Attribute.Make(Color.BrightBlue, Color.Black),
        "proposed" => Attribute.Make(Color.BrightMagenta, Color.Black),
        "archived" or "merged" => Attribute.Make(Color.DarkGray, Color.Black),
        _ => Attribute.Make(Color.Gray, Color.Black),
    };

    public static readonly Attribute Dim = Attribute.Make(Color.DarkGray, Color.Black);
    public static readonly Attribute Id = Attribute.Make(Color.BrightYellow, Color.Black);
    public static readonly Attribute Title = Attribute.Make(Color.Gray, Color.Black);
    public static readonly Attribute Selected = Attribute.Make(Color.White, Color.DarkGray);
}
