using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace SpeakKing
{
    internal sealed class TitleBar : Panel
    {
        internal static readonly Color Surface = Color.FromArgb(15, 15, 15);
        private static readonly Color Ink = Color.FromArgb(239, 239, 239);
        private const int ButtonWidth = 46;
        private readonly Form window;
        private readonly Button maximize;
        private Color[] ambient;

        internal TitleBar(Form window)
        {
            this.window = window;
            Dock = DockStyle.Top;
            Height = 36;
            BackColor = Surface;
            DoubleBuffered = true;
            ResizeRedraw = true;
            AccessibleName = Program.Name;

            var buttons = new Panel { Dock = DockStyle.Right, Width = 3 * ButtonWidth, BackColor = Color.Transparent };
            buttons.Controls.Add(CaptionButton("Minimize", () => window.WindowState = FormWindowState.Minimized,
                (graphics, pen) => graphics.DrawLine(pen, -5, 0, 5, 0), Color.FromArgb(42, 42, 42)));
            maximize = CaptionButton("Maximize", ToggleMaximized, PaintMaximize, Color.FromArgb(42, 42, 42));
            buttons.Controls.Add(maximize);
            buttons.Controls.Add(CaptionButton("Close", window.Close, PaintClose, Color.FromArgb(180, 31, 53)));
            Controls.Add(buttons);
            window.SizeChanged += (sender, args) =>
            {
                maximize.AccessibleName = window.WindowState == FormWindowState.Maximized ? "Restore" : "Maximize";
                maximize.Invalidate();
            };
        }

        private static Button CaptionButton(string name, Action click, Action<Graphics, Pen> paint, Color hover)
        {
            var button = new Button
            {
                AccessibleName = name,
                BackColor = Color.Transparent,
                FlatStyle = FlatStyle.Flat,
                Dock = DockStyle.Right,
                Width = ButtonWidth,
                Margin = Padding.Empty,
                UseVisualStyleBackColor = false
            };
            button.FlatAppearance.BorderSize = 0;
            button.FlatAppearance.MouseOverBackColor = hover;
            button.FlatAppearance.MouseDownBackColor = Color.FromArgb(67, 67, 67);
            button.Click += (sender, args) => click();
            button.Paint += (sender, args) =>
            {
                GraphicsState state = args.Graphics.Save();
                args.Graphics.TranslateTransform(button.Width / 2f, button.Height / 2f);
                args.Graphics.ScaleTransform(button.Height / 36f, button.Height / 36f);
                using (var pen = new Pen(Ink, 1f))
                    paint(args.Graphics, pen);
                args.Graphics.Restore(state);
            };
            return button;
        }

        internal void SetAmbient(string value)
        {
            if (value.Length == 0)
                ambient = null;
            else
            {
                string[] stops = value.Split(',');
                if (stops.Length != 5)
                    return;
                var colors = new Color[stops.Length];
                for (int i = 0; i < stops.Length; i++)
                {
                    int rgb;
                    if (stops[i].Length != 6 || !Int32.TryParse(stops[i], NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out rgb))
                        return;
                    colors[i] = Color.FromArgb(255, Math.Min(100, rgb >> 16), Math.Min(100, (rgb >> 8) & 255), Math.Min(100, rgb & 255));
                }
                ambient = colors;
            }
            Invalidate(true);
        }

        protected override void OnPaintBackground(PaintEventArgs e)
        {
            if (ambient == null || Width < 2 || Height < 2)
            {
                base.OnPaintBackground(e);
                return;
            }
            using (var brush = new LinearGradientBrush(ClientRectangle, ambient[0], ambient[4], LinearGradientMode.Horizontal))
            {
                brush.InterpolationColors = new ColorBlend
                {
                    Colors = ambient,
                    Positions = new[] { 0f, .25f, .5f, .75f, 1f }
                };
                e.Graphics.FillRectangle(brush, ClientRectangle);
            }
        }

        private void ToggleMaximized()
        {
            window.WindowState = window.WindowState == FormWindowState.Maximized
                ? FormWindowState.Normal : FormWindowState.Maximized;
        }

        private static void PaintClose(Graphics graphics, Pen pen)
        {
            graphics.DrawLine(pen, -4.5f, -4.5f, 4.5f, 4.5f);
            graphics.DrawLine(pen, -4.5f, 4.5f, 4.5f, -4.5f);
        }

        private void PaintMaximize(Graphics graphics, Pen pen)
        {
            if (window.WindowState == FormWindowState.Maximized)
            {
                Stroke(graphics, pen, -2, -3, -2, -6, 6, -6, 6, 2, 3, 2);
                graphics.DrawRectangle(pen, -5, -3, 8, 8);
            }
            else
                graphics.DrawRectangle(pen, -5, -5, 10, 10);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button == MouseButtons.Left)
            {
                ReleaseCapture();
                Point screenPoint = PointToScreen(e.Location);
                int position = (screenPoint.X & 0xffff) | (screenPoint.Y << 16);
                int action = e.Clicks == 2 ? 0xa3 : 0xa1;
                SendMessage(window.Handle, action, (IntPtr)2, (IntPtr)position);
            }
        }

        private static void Stroke(Graphics graphics, Pen pen, params float[] coordinates)
        {
            var points = new PointF[coordinates.Length / 2];
            for (int i = 0; i < points.Length; i++)
                points[i] = new PointF(coordinates[i * 2], coordinates[i * 2 + 1]);
            graphics.DrawLines(pen, points);
        }

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    }
}
