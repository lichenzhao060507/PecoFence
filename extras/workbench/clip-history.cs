// Local Windows clipboard history. No polling, no file access.
using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Windows.ApplicationModel.DataTransfer;

static class History {
    static string Preview(string text) {
        string s = Regex.Replace(text.Substring(0, Math.Min(text.Length, 512)), @"\s+", " ").Trim();
        if (Regex.IsMatch(s, @"(?i)密码|验证码|口令|密钥|password|passcode|token|secret|api[_ -]?key|bearer|otp|sk-|://[^/ ]+:[^/ ]+@|(?<!\d)\d{4,8}(?!\d)|(?:\d[ -]?){13,}|[a-z0-9_+/=-]{32,}"))
            return "敏感内容已隐藏";
        if (s.Length <= 94) return s;
        return s.Substring(0, Char.IsHighSurrogate(s[93]) ? 93 : 94) + "…";
    }
    static string Thumbnail(Image image) {
        double scale = Math.Min(1, Math.Min(192.0/image.Width, 104.0/image.Height));
        using (var thumb = new Bitmap(image, Math.Max(1,(int)Math.Round(scale*image.Width)), Math.Max(1,(int)Math.Round(scale*image.Height))))
        using (var bytes = new MemoryStream()) {
            thumb.Save(bytes, System.Drawing.Imaging.ImageFormat.Png);
            return Convert.ToBase64String(bytes.ToArray());
        }
    }
    static object Entry(ClipboardHistoryItem item) {
        string sample = "暂不支持预览", thumb = null;
        try {
            var data = item.Content;
            if (data.Contains(StandardDataFormats.Text))
                sample = Preview(data.GetTextAsync().AsTask().Result);
            else if (data.Contains(StandardDataFormats.Bitmap)) {
                var bitmap = data.GetBitmapAsync().AsTask().Result;
                using (var source = bitmap.OpenReadAsync().AsTask().Result)
                using (var stream = source.AsStreamForRead())
                using (var image = Image.FromStream(stream)) {
                    sample = image.Width + " × " + image.Height;
                    thumb = Thumbnail(image);
                }
            }
        } catch (Exception) { sample = "预览不可用"; }
        return new { id=item.Id, stamp=item.Timestamp.LocalDateTime.ToString("MM-dd HH:mm"), sample, thumb };
    }
    static object Run(string op) {
        if (op == "selftest") {
            using (var bmp = new Bitmap(640,360))
                return new { sample=Preview("测试\n文字"), url=Preview("https://example.org"), mask=Preview("123456"), thumb=Thumbnail(bmp) };
        }
        if (!Clipboard.IsHistoryEnabled()) return new { status="Disabled" };
        var result = Clipboard.GetHistoryItemsAsync().AsTask().Result;
        string status = result.Status.ToString();
        if (status == "Success" && op == "preview")
            return new { status, entries=result.Items.Take(20).Select(Entry).ToArray() };
        if (status == "Success" && op == "copy") {
            string id = Console.ReadLine();
            var match = result.Items.FirstOrDefault(i => i.Id == id);
            status = match == null ? "Expired" : Clipboard.SetHistoryItemAsContent(match).ToString();
        }
        return new { status };
    }
    [System.Runtime.InteropServices.DllImport("combase.dll")]
    static extern int RoInitialize(uint flags);
    [STAThread]
    static void Main(string[] args) {
        Console.InputEncoding = Console.OutputEncoding = new UTF8Encoding(false);
        RoInitialize(0);
        var json = new JavaScriptSerializer { MaxJsonLength = 8000000 };
        try { Console.Write(json.Serialize(Run(args.Single()))); }
        catch (Exception e) {
            Console.Write(json.Serialize(new {status="Error", type=e.GetType().Name, hr=e.HResult}));
            Environment.ExitCode = 1;
        }
    }
}
