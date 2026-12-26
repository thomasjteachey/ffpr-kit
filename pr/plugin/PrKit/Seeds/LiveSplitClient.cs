using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace PrKit.Seeds
{
    // Talks to LiveSplit's TCP server (LiveSplit: right-click > Control > Start TCP Server; port
    // 16834 by default), without the game (PrKit.Tests and the mods' tests run it against a stand-in server). Commands
    // are lines ending in \r\n; only get* commands answer. The run's game time is ours (RunClock):
    // LiveSplit's game time is set to it at every change and paused while ours doesn't count
    // (loads), so its Game Time comparison shows the load-free time and Real Time stays its own.
    // All network work is on one background thread; the game thread only queues and never waits.
    public sealed class LiveSplitClient : IDisposable
    {
        public string Host = "127.0.0.1";
        public int Port = 16834;
        public volatile bool Enabled;
        public volatile string Status = "Off";
        public Action<string> Log;
        public string Tag = "[run]";        // the mod's, before each log line
        public int RetryMs = 3000, ReplyMs = 1000;

        enum Kind { NewRun, Resume, Split, Final, Counting }
        struct Cmd { public Kind Kind; public double Time; public bool Counting; }

        readonly object gate = new object();
        readonly Queue<Cmd> queue = new Queue<Cmd>();
        readonly AutoResetEvent wake = new AutoResetEvent(false);
        Thread worker;
        volatile bool disposed;
        // the run as the game last reported it, for a (re)connect
        bool live, liveCounting, pendingNewRun;
        double liveTime;
        TcpClient client;
        NetworkStream stream;
        StreamReader reader;
        readonly List<string> sent = new List<string>();   // the last lines sent (tests, the Track page)

        public void Start()
        {
            if (worker != null) return;
            worker = new Thread(Run) { IsBackground = true, Name = "run-livesplit" };
            worker.Start();
        }

        // a New Game: LiveSplit's run restarts
        public void NewRun(double t, bool counting) => Push(new Cmd { Kind = Kind.NewRun, Time = t, Counting = counting }, true, t, counting, newRun: true);
        // a run carried on (a save loaded): LiveSplit starts if it isn't running, then takes our time
        public void Resume(double t, bool counting) => Push(new Cmd { Kind = Kind.Resume, Time = t, Counting = counting }, true, t, counting);
        public void Split(double t) => Push(new Cmd { Kind = Kind.Split, Time = t, Counting = true }, true, t, true);
        public void Final(double t) => Push(new Cmd { Kind = Kind.Final, Time = t }, false, t, false);
        // our clock stopped or started counting (a load began or ended)
        public void Counting(bool on, double t) => Push(new Cmd { Kind = Kind.Counting, Time = t, Counting = on }, true, t, on);
        // the run is no longer live (the title after a finished run, another seed)
        public void Idle() { lock (gate) { live = false; pendingNewRun = false; queue.Clear(); } }

        void Push(Cmd c, bool isLive, double t, bool counting, bool newRun = false)
        {
            lock (gate)
            {
                live = isLive; liveTime = t; liveCounting = counting;
                if (newRun) { pendingNewRun = true; queue.Clear(); }
                if (client != null) queue.Enqueue(c);
                else if (c.Kind == Kind.Final) queue.Enqueue(c);   // a finish waits for the next connect
                if (queue.Count > 64) queue.Dequeue();
            }
            wake.Set();
        }

        public string[] Sent() { lock (sent) return sent.ToArray(); }

        void Run()
        {
            long nextTry = 0;
            while (!disposed)
            {
                try
                {
                    if (!Enabled) { Close("Off"); wake.WaitOne(500); continue; }
                    if (client == null)
                    {
                        if (Environment.TickCount64 < nextTry) { wake.WaitOne(250); continue; }
                        if (!Connect()) { nextTry = Environment.TickCount64 + RetryMs; continue; }
                        OnConnect();
                    }
                    Cmd? next = null;
                    lock (gate) if (queue.Count > 0) next = queue.Dequeue();
                    if (next == null) { wake.WaitOne(500); continue; }
                    Do(next.Value);
                }
                catch (Exception e) when (e is IOException || e is SocketException || e is ObjectDisposedException || e is InvalidOperationException)
                {
                    Close("Not connected (" + e.GetType().Name + ")");
                    nextTry = Environment.TickCount64 + RetryMs;
                }
                catch (Exception e)
                {
                    Log?.Invoke($"{Tag} livesplit: {e}");
                    Close("Not connected");
                    nextTry = Environment.TickCount64 + RetryMs;
                }
            }
            Close("Off");
        }

        bool Connect()
        {
            var c = new TcpClient { NoDelay = true };
            try
            {
                var task = c.ConnectAsync(Host, Port);
                if (!task.Wait(500) || !c.Connected) { c.Dispose(); Status = $"Not connected (no LiveSplit server on {Host}:{Port})"; return false; }
            }
            catch (Exception) { c.Dispose(); Status = $"Not connected (no LiveSplit server on {Host}:{Port})"; return false; }
            stream = c.GetStream();
            stream.ReadTimeout = ReplyMs;
            reader = new StreamReader(stream, Encoding.UTF8);
            lock (gate)
            {
                client = c;
                // what queued while disconnected is replaced by OnConnect's catch-up, except a finish
                var finals = queue.ToArray();
                queue.Clear();
                foreach (var q in finals) if (q.Kind == Kind.Final) queue.Enqueue(q);
            }
            Status = $"Connected ({Host}:{Port})";
            Log?.Invoke($"{Tag} livesplit: connected to {Host}:{Port}");
            return true;
        }

        // a (re)connect mid-run: catch LiveSplit up with the run as it is now
        void OnConnect()
        {
            bool l, nr, cnt; double t;
            lock (gate) { l = live; nr = pendingNewRun; t = liveTime; cnt = liveCounting; pendingNewRun = false; }
            if (!l) return;
            Do(new Cmd { Kind = nr ? Kind.NewRun : Kind.Resume, Time = t, Counting = cnt });
        }

        void Do(Cmd c)
        {
            var gt = "setgametime " + RunClock.LiveSplitTime(c.Time);
            switch (c.Kind)
            {
                case Kind.NewRun:
                    lock (gate) pendingNewRun = false;
                    Send("reset"); Send("starttimer"); Send("initgametime"); Send(gt);
                    Send(c.Counting ? "unpausegametime" : "pausegametime");
                    break;
                case Kind.Resume:
                {
                    var phase = Query("getcurrenttimerphase");
                    if (phase == "Ended") break;   // LiveSplit's run is over: leave it as it is
                    if (phase == "NotRunning") { Send("starttimer"); Send("initgametime"); }
                    Send(gt);
                    Send(c.Counting ? "unpausegametime" : "pausegametime");
                    break;
                }
                case Kind.Split: Send(gt); Send("split"); break;
                case Kind.Final: Send(gt); Send("split"); Send("pausegametime"); break;
                case Kind.Counting: Send(gt); Send(c.Counting ? "unpausegametime" : "pausegametime"); break;
            }
        }

        void Send(string line)
        {
            var bytes = Encoding.UTF8.GetBytes(line + "\r\n");
            stream.Write(bytes, 0, bytes.Length);
            stream.Flush();
            lock (sent) { sent.Add(line); if (sent.Count > 200) sent.RemoveAt(0); }
        }

        // a command that answers with one line ("" if it doesn't answer in time)
        string Query(string line)
        {
            Send(line);
            try { return (reader.ReadLine() ?? "").Trim(); }
            catch (IOException) when (client != null && client.Connected) { return ""; }   // a read timeout
        }

        void Close(string status)
        {
            TcpClient c;
            lock (gate) { c = client; client = null; }
            if (c != null)
            {
                try { c.Close(); } catch (Exception) { }
                Log?.Invoke($"{Tag} livesplit: disconnected");
            }
            stream = null; reader = null;
            Status = status;
        }

        public void Dispose()
        {
            disposed = true;
            wake.Set();
        }
    }
}
