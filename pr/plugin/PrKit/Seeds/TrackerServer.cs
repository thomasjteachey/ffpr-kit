using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace PrKit.Seeds
{
    // The autotracker's local web server, without the game (RunTracker feeds it): 127.0.0.1 only, GET /tracker.json is the tracker's JSON and GET / a small overlay page for OBS
    // browser sources, both with Access-Control-Allow-Origin: * so a community tracker's page can fetch
    // them. A plain TcpListener (no http.sys / HttpListener, so it runs the same under Wine on a Steam Deck).
    public sealed class TrackerServer
    {
        volatile string json = "{}";
        TcpListener listener;
        Thread thread;
        public Action<string> Log = _ => { };
        public string Tag = "[run]";        // the mod's, before each log line
        public string Overlay = OverlayPage("Run tracker", "''");
        public int Port { get; private set; }
        public int Served;
        public string Status = "Off";

        public string Json { get => json; set => json = value ?? "{}"; }

        // port 0: any free one (tests); the port actually used is Port
        public bool Start(int port)
        {
            if (listener != null) return true;
            try
            {
                listener = new TcpListener(IPAddress.Loopback, port);
                listener.Start();
                Port = ((IPEndPoint)listener.LocalEndpoint).Port;
                Status = $"http://127.0.0.1:{Port}/";
                var l = listener;
                thread = new Thread(() => Loop(l)) { IsBackground = true, Name = "run-tracker" };
                thread.Start();
                Log($"{Tag} tracker: serving http://127.0.0.1:{Port}/tracker.json");
                return true;
            }
            catch (Exception e)
            {
                Status = "Couldn't start: " + e.Message;
                Log($"{Tag} tracker: the server couldn't start on port {port}: {e.Message}");
                listener = null;
                return false;
            }
        }

        public void Stop()
        {
            try { listener?.Stop(); } catch (Exception) { }
            listener = null;
            Port = 0;
            Status = "Off";
        }

        void Loop(TcpListener l)
        {
            while (true)
            {
                TcpClient c;
                try { c = l.AcceptTcpClient(); }
                catch (Exception) { return; }   // stopped
                try { using (c) Serve(c); }
                catch (Exception) { }
            }
        }

        void Serve(TcpClient c)
        {
            c.ReceiveTimeout = 2000; c.SendTimeout = 2000;
            var s = c.GetStream();
            var r = new StreamReader(s, Encoding.ASCII, false, 1024, leaveOpen: true);
            var first = r.ReadLine() ?? "";
            string line;
            while (!string.IsNullOrEmpty(line = r.ReadLine())) { }   // the headers
            var parts = first.Split(' ');
            string method = parts.Length > 0 ? parts[0] : "", path = parts.Length > 1 ? parts[1] : "/";
            int q = path.IndexOf('?');
            if (q >= 0) path = path.Substring(0, q);
            string status = "200 OK", type = "application/json; charset=utf-8", body = "";
            if (method == "OPTIONS") status = "204 No Content";
            else if (method != "GET" && method != "HEAD") { status = "405 Method Not Allowed"; type = "text/plain"; body = "GET only"; }
            else if (path == "/tracker.json" || path == "/json") body = json;
            else if (path == "/" || path == "/overlay") { type = "text/html; charset=utf-8"; body = Overlay; }
            else { status = "404 Not Found"; type = "text/plain"; body = "Not found: try /tracker.json or /"; }
            var bytes = Encoding.UTF8.GetBytes(body);
            var head = $"HTTP/1.1 {status}\r\nContent-Type: {type}\r\nContent-Length: {(method == "OPTIONS" ? 0 : bytes.Length)}\r\n" +
                       "Access-Control-Allow-Origin: *\r\nAccess-Control-Allow-Methods: GET, OPTIONS\r\nAccess-Control-Allow-Headers: *\r\n" +
                       "Cache-Control: no-store\r\nConnection: close\r\n\r\n";
            var hb = Encoding.ASCII.GetBytes(head);
            s.Write(hb, 0, hb.Length);
            if (method == "GET") s.Write(bytes, 0, bytes.Length);
            s.Flush();
            Interlocked.Increment(ref Served);
        }

        // an OBS browser source (add http://127.0.0.1:<port>/ at 400 x 600 or so): the time, the gap to the run raced
        // against, the counts and the objectives, refreshed every second. counts: the mod's own line under the time, a
        // JavaScript expression over j (the tracker's JSON) that makes HTML
        public static string OverlayPage(string title, string counts) => Page.Replace("{TITLE}", title).Replace("{COUNTS}", counts);

        const string Page = @"<!doctype html><html><head><meta charset=""utf-8""><title>{TITLE}</title>
<style>body{margin:0;padding:8px;font:16px/1.35 system-ui,sans-serif;color:#fff;background:transparent;text-shadow:0 0 3px #000,0 0 3px #000}
.t{font:bold 34px ui-monospace,monospace}.d{opacity:.55}.ok{color:#8f8}h3{margin:8px 0 2px;font-size:15px}.p{color:#fc6}.b{color:#f88}</style></head>
<body><div id=t class=t>-</div><div id=r></div><div id=c></div><div id=o></div>
<script>
function fmt(s){s=Math.floor(s);var h=Math.floor(s/3600),m=Math.floor(s/60)%60,x=s%60;return(h?h+':'+String(m).padStart(2,'0'):m)+':'+String(x).padStart(2,'0')}
function esc(s){return String(s).replace(/[&<>]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}
async function tick(){try{var j=await (await fetch('/tracker.json',{cache:'no-store'})).json();
var tm=j.time||{};document.getElementById('t').innerHTML=(tm.started?fmt(tm.finished?tm.final:tm.seconds):'-')+(tm.finished?' <span class=ok>final</span>':'')+(j.practice?' <span class=p>practice</span>':'');
var ra=j.race||{};document.getElementById('r').innerHTML=ra.text?'<span class='+(ra.ahead?'ok':'b')+'>'+esc(ra.text)+'</span>':'';
document.getElementById('c').innerHTML={COUNTS};
var h='';(j.objectives||[]).forEach(function(o){h+='<h3 class='+(o.complete?'ok':'')+'>'+esc(o.letter+'  '+o.result)+'</h3>';(o.conditions||[]).forEach(function(k){h+='<div class='+(k.met?'d':'')+'>'+esc(k.text)+' '+esc(k.progress||'')+'</div>'})});
document.getElementById('o').innerHTML=h}catch(e){}}
tick();setInterval(tick,1000);
</script></body></html>";
    }
}
