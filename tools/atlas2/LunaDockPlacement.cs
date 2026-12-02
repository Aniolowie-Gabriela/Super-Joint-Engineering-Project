namespace Atlas2;

internal static class LunaDockPlacement
{
    internal static Point Clamp(Rectangle area, Size size, Point desired) =>
        new(Math.Clamp(desired.X, area.Left, Math.Max(area.Left, area.Right - size.Width)),
            Math.Clamp(desired.Y, area.Top, Math.Max(area.Top, area.Bottom - size.Height)));

    internal static Rectangle Position(Rectangle area, Size size, Point? offset, Rectangle? avoid)
    {
        var desired = offset is { } saved
            ? new Point(area.Left + saved.X, area.Top + saved.Y)
            : new Point(area.Left + (area.Width - size.Width) / 2, area.Bottom - size.Height);
        var bounds = new Rectangle(Clamp(area, size, desired), size);
        if (avoid is not { } target || !bounds.IntersectsWith(target)) return bounds;
        if (offset is null)
        {
            var top = new Rectangle(bounds.Left, area.Top, size.Width, size.Height);
            if (!top.IntersectsWith(target)) return top;
        }

        Point[] alternatives = [
            new(bounds.Left, target.Top - size.Height), new(bounds.Left, target.Bottom),
            new(target.Left - size.Width, bounds.Top), new(target.Right, bounds.Top)
        ];
        return alternatives.Select(point => new Rectangle(Clamp(area, size, point), size))
            .Where(other => !other.IntersectsWith(target))
            .OrderBy(other => Math.Abs(other.X - bounds.X) + Math.Abs(other.Y - bounds.Y))
            .FirstOrDefault(bounds);
    }
}
