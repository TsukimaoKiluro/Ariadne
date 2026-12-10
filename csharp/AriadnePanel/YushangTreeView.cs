using Terminal.Gui;
using Attribute = Terminal.Gui.Attribute;

namespace Yushang.Ariadne.Panel;

/// <summary>一行树：按片段上色（树线灰、字形按状态、id 黄、标题灰），选中行反白。</summary>
public sealed class YushangTreeLine
{
    public List<(string Text, Attribute Attr)> Segments = new();
    public string Status = "";
    public string NodeId = "";
    public YushangNode? Node;
}

/// <summary>
/// 自己画的树：TextView 只能整块一个颜色，所以这里逐行逐片段 SetAttribute，
/// 拿到跟 DSH 面板一样的着色（灰树线、绿 ✓、红 ⊘、黄 id、反白选中）。
/// </summary>
public sealed class YushangTreeView : View
{
    public List<YushangTreeLine> Lines { get; } = new();
    public int SelectedIndex { get; private set; }
    public event Action<int>? SelectionChanged;

    private int _top;

    public YushangTreeView()
    {
        CanFocus = true;
        ColorScheme = YushangTheme.Base;
    }

    public void SetLines(List<YushangTreeLine> lines)
    {
        Lines.Clear();
        Lines.AddRange(lines);
        if (SelectedIndex >= Lines.Count) SelectedIndex = Math.Max(0, Lines.Count - 1);
        SetNeedsDisplay();
    }

    public void Select(int index)
    {
        if (Lines.Count == 0) return;
        SelectedIndex = Math.Clamp(index, 0, Lines.Count - 1);
        EnsureVisible();
        SelectionChanged?.Invoke(SelectedIndex);
        SetNeedsDisplay();
    }

    private void EnsureVisible()
    {
        var height = Math.Max(1, Bounds.Height);
        if (SelectedIndex < _top) _top = SelectedIndex;
        if (SelectedIndex >= _top + height) _top = SelectedIndex - height + 1;
        _top = Math.Max(0, Math.Min(_top, Math.Max(0, Lines.Count - height)));
    }

    public override void Redraw(Rect bounds)
    {
        base.Redraw(bounds);
        if (Lines.Count == 0) return;
        EnsureVisible();
        var width = Bounds.Width;
        var height = Bounds.Height;
        for (var row = 0; row < height; row++)
        {
            var index = _top + row;
            if (index >= Lines.Count) break;
            Move(0, row);
            var line = Lines[index];
            var selected = index == SelectedIndex;
            var used = 0;
            foreach (var (text, attr) in line.Segments)
            {
                if (used >= width) break;
                var chunk = text.Length > width - used ? text[..(width - used)] : text;
                Driver.SetAttribute(selected ? YushangTheme.Selected : attr);
                Driver.AddStr(chunk);
                used += chunk.Length;
            }
            if (used < width)
            {
                Driver.SetAttribute(selected ? YushangTheme.Selected : YushangTheme.Base.Normal);
                Driver.AddStr(new string(' ', width - used));
            }
        }
    }

    public override bool ProcessKey(KeyEvent keyEvent)
    {
        switch (keyEvent.Key)
        {
            case Key.CursorUp:
                Select(SelectedIndex - 1);
                return true;
            case Key.CursorDown:
                Select(SelectedIndex + 1);
                return true;
            case Key.PageUp:
                Select(SelectedIndex - Math.Max(1, Bounds.Height - 1));
                return true;
            case Key.PageDown:
                Select(SelectedIndex + Math.Max(1, Bounds.Height - 1));
                return true;
            case Key.Home:
                Select(0);
                return true;
            case Key.End:
                Select(Lines.Count - 1);
                return true;
            default:
                return base.ProcessKey(keyEvent);
        }
    }

    public override bool MouseEvent(MouseEvent mouseEvent)
    {
        if (mouseEvent.Flags.HasFlag(MouseFlags.Button1Clicked))
        {
            var index = _top + mouseEvent.Y;
            if (index >= 0 && index < Lines.Count)
            {
                Select(index);
                SetFocus();
                return true;
            }
        }
        return base.MouseEvent(mouseEvent);
    }
}
