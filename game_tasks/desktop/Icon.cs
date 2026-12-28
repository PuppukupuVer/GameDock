// 将项目现有的像素手柄矢量图标绘制为 Windows 多分辨率 ICO。
using System;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

class AppIcon
{
    [STAThread]
    static void Main(string[] args)
    {
        var sizes = new int[]{16,20,24,32,40,48,64,96,128,256};
        var images = new List<byte[]>();
        foreach (int size in sizes)
        {
            var visual = new DrawingVisual();
            using (var dc=visual.RenderOpen())
            {
                dc.PushTransform(new ScaleTransform(size/48.0,size/48.0));
                var gamepad = Geometry.Parse("M17 7h14v4h6v4h4v8h3v13h-4v4h-7v-4h-4v-4H19v4h-4v4H8v-4H4V23h3v-8h4v-4h6z");
                var buttons = Geometry.Parse("M14 17h4v4h4v4h-4v4h-4v-4h-4v-4h4zm14 6h4v4h-4zm5-5h4v4h-4z");
                var turquoise = new LinearGradientBrush(Color.FromRgb(36,198,187),Color.FromRgb(4,116,131),72);
                dc.DrawGeometry(turquoise,null,gamepad);
                dc.DrawGeometry(Brushes.White,null,buttons);
                dc.Pop();
            }
            var bmp = new RenderTargetBitmap(size,size,96,96,PixelFormats.Pbgra32);
            bmp.Render(visual);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(bmp));
            using (var stream = new MemoryStream()) { png.Save(stream); images.Add(stream.ToArray()); }
        }
        using (var writer=new BinaryWriter(File.Create(args[0])))
        {
            writer.Write((ushort)0);writer.Write((ushort)1);writer.Write((ushort)sizes.Length);
            int offset=6+16*sizes.Length;
            for (int i=0;i<sizes.Length;i++)
            {
                writer.Write((byte)sizes[i]);writer.Write((byte)sizes[i]);writer.Write((ushort)0);
                writer.Write((ushort)1);writer.Write((ushort)32);
                writer.Write(images[i].Length);writer.Write(offset);
                offset+=images[i].Length;
            }
            foreach (var image in images) writer.Write(image);
        }
    }
}
