using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class KestirLocal : Form {
    private static readonly string Title = "KESTIR CODE " + typeof(KestirLocal).Assembly.GetName().Version.ToString(3);
    private readonly WebView2 browser = new WebView2();
    private readonly Process server = new Process();
    private readonly bool smoke;
    private readonly string root = AppDomain.CurrentDomain.BaseDirectory;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();
    private readonly System.Windows.Forms.Timer deadline = new System.Windows.Forms.Timer();
    // The page only shows the state. A trusted click may ask for the native prompt; only the native
    // prompt (default Cancel) and readyForUpdate() can start an update, and only a clean close after it restarts.
    private static readonly Regex States = new Regex("^(hidden|available|preparing|waiting|saving|failed|restart)$");
    private string origin, state = "hidden", idle = "hidden";
    private bool launched, quit, closing, ready, picking, checking, updating, installed, prompting, consent, restart, relaunch;
    private int result = 1;
    private readonly string documentGate = "document-" + Guid.NewGuid().ToString("N") + " ";
    // Bind before page scripts. The bridge never takes a file path from a script call.
    private const string DocumentClicks = @"
        (() => {
            const post = chrome.webview.postMessage.bind(chrome.webview);
            const stringify = JSON.stringify;
            window.kestirWindowsDocs = true;
            addEventListener('click', event => {
                if (!event.isTrusted || event.button !== 0 || !(event.target instanceof Element)) return;
                const button = event.target.closest('a.md-file[data-open],button.md-native,button.md-finder,button[data-win-document]');
                if (!button || button.disabled || !button.isConnected) return;
                const target = button.dataset.reveal || button.dataset.open;
                const action = button.dataset.reveal ? 'reveal' : button.dataset.fileAction || 'preview';
                const workspace_id = button.closest('[data-folder]')?.dataset.folder || window.kestir?.workspace || 'default';
                if (!target || target.length > 2048 || !['preview','native','reveal'].includes(action)) return;
                event.preventDefault();
                event.stopImmediatePropagation();
                post('DOCUMENT_GATE' + stringify({action,target,workspace_id}));
            },true);
        })();";

    [STAThread]
    public static int Main(string[] args) {
        bool smoke = args.Length == 1 && args[0] == "--self-test";
        bool first, again;
        int code;
        using (var single = new Mutex(true, smoke ? null : @"Local\KESTIR.CODE.Local.Desktop", out first)) {
            if (!first) return 73;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var app = new KestirLocal(smoke)) {
                Application.Run(app);
                code = app.result;
                again = !smoke && code == 0 && app.relaunch;
            }
            single.ReleaseMutex();
        }
        if (again) Relaunch();
        return code;
    }

    // Only the fixed Start menu entry that install.ps1 verified, never a path from the page or the backend.
    private static void Relaunch() {
        try {
            var menu = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            if (!Path.IsPathRooted(menu)) throw new IOException();
            var link = Path.Combine(menu, "KESTIR CODE.lnk");
            if (!File.Exists(link) || (File.GetAttributes(link) & FileAttributes.ReparsePoint) != 0) throw new IOException();
            var start = new ProcessStartInfo(link);
            start.UseShellExecute = true;
            start.WorkingDirectory = menu;
            using (Process.Start(start)) {}
        } catch (Exception) {
            MessageBox.Show("The update is installed. Open KESTIR CODE from the Start menu.", Title);
        }
    }

    protected override bool ShowWithoutActivation { get { return smoke; } }

    private KestirLocal(bool test) {
        smoke = test;
        Text = Title;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(720, 520);
        Size = new Size(1300, 850);
        AutoScaleMode = AutoScaleMode.Dpi;
        if (smoke) { Opacity = 0; ShowInTaskbar = false; }
        browser.Dock = DockStyle.Fill;
        Controls.Add(browser);
        deadline.Interval = 45000;
        deadline.Tick += delegate { Fail("start-timeout"); };
        Shown += Start;
        FormClosing += RequestClose;
        FormClosed += delegate {
            deadline.Dispose();
            browser.Dispose();
            if (launched && !server.HasExited) {
                try { server.StandardInput.Close(); } catch (IOException) {}
                if (!server.WaitForExit(6000)) server.Kill();
            }
            server.Dispose();
        };
    }

    private void Stage(string code) {
        if (smoke) File.AppendAllText(Path.Combine(Environment.CurrentDirectory, "desktop-smoke.log"), code + "\n");
    }

    private void End(int code) {
        if (quit) return;
        result = code;
        quit = true;
        Close();
    }

    private void Fail(string code) {
        if (quit) return;
        deadline.Stop();
        Stage(code);
        if (!smoke) MessageBox.Show(this, "KESTIR CODE could not start. Check the installation and Microsoft Edge WebView2 Runtime. (" + code + ")", Title,
                                    MessageBoxButtons.OK, MessageBoxIcon.Error);
        End(1);
    }

    private async void Start(object sender, EventArgs e) {
        Stage("title " + Text);
        deadline.Start();
        try {
            var start = new ProcessStartInfo(Path.Combine(root, @"python\python.exe"),
                "-I -B -X utf8 -u app\\windows\\desktop.py" + (smoke ? " --self-test" : ""));
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardInput = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            start.StandardOutputEncoding = Encoding.UTF8;
            server.StartInfo = start;
            if (smoke) {
                // A desktop check cannot invoke either model, even if a future route regresses.
                start.EnvironmentVariables.Remove("CLAUDE_CODE_OAUTH_TOKEN");
                start.EnvironmentVariables.Remove("ANTHROPIC_API_KEY");
                start.EnvironmentVariables.Remove("OPENAI_API_KEY");
            }
            if (!server.Start()) { Fail("backend"); return; }
            launched = true;
            server.BeginErrorReadLine(); // Never log provider or database diagnostics.
            var line = await server.StandardOutput.ReadLineAsync();
            if (quit) return;
            var match = Regex.Match(line ?? "", @"^ready ([0-9]{1,5}) ([a-f0-9]{64})$");
            if (!match.Success) { Fail("backend-start"); return; }
            Stage("backend-ready");
            origin = "http://127.0.0.1:" + match.Groups[1].Value + "/";
            var profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "KESTIR Core", smoke ? "TestWebView" : "LocalWebView");
            var env = await CoreWebView2Environment.CreateAsync(null, profile, null);
            if (quit) return;
            await browser.EnsureCoreWebView2Async(env);
            if (quit) return;
            var web = browser.CoreWebView2;
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.IsStatusBarEnabled = false;
            web.Settings.IsPasswordAutosaveEnabled = false;
            web.Settings.IsGeneralAutofillEnabled = false;
            web.Settings.AreDefaultContextMenusEnabled = false;
            web.NavigationStarting += (o, nav) => { if (nav.Uri != origin || nav.IsRedirected) nav.Cancel = true; };
            web.NewWindowRequested += (o, next) => {
                next.Handled = true;
                Uri link;
                // Only a click on a plain web address in a reply, and only in the default browser.
                if (next.IsUserInitiated && Uri.TryCreate(next.Uri, UriKind.Absolute, out link) && link.UserInfo == "" &&
                    (link.Scheme == Uri.UriSchemeHttps || link.Scheme == Uri.UriSchemeHttp))
                    try { Process.Start(new ProcessStartInfo(link.AbsoluteUri) { UseShellExecute = true }); } catch { }
            };
            web.DownloadStarting += (o, download) => { download.Cancel = true; };
            web.PermissionRequested += (o, permission) => { permission.State = CoreWebView2PermissionState.Deny; };
            web.ProcessFailed += (o, error) => { if (!quit) Fail("webview-process"); };
            web.WebMessageReceived += Message;
            web.NavigationCompleted += Loaded;
            var cookie = web.CookieManager.CreateCookie("kestir", match.Groups[2].Value, "127.0.0.1", "/");
            cookie.IsHttpOnly = true;
            cookie.IsSecure = false;
            cookie.SameSite = CoreWebView2CookieSameSiteKind.Strict;
            web.CookieManager.AddOrUpdateCookie(cookie);
            // Only the native dialog can register a folder. Document clicks use an existing project.
            await web.AddScriptToExecuteOnDocumentCreatedAsync(
                "if (window===top && location.href==='" + origin + "') {" +
                "window.kestirWindows=true;" +
                (smoke ? "" : DocumentClicks.Replace("DOCUMENT_GATE", documentGate)) +
                "window.webkit={messageHandlers:{chooseFolder:{postMessage:()=>chrome.webview.postMessage('choose')}}};" +
                // A real user click on the update button only asks for the native prompt. It authorizes nothing.
                "document.addEventListener('click',function(e){var b=e.isTrusted&&e.target instanceof Element&&e.target.closest('#app-update');" +
                "if(b&&!b.hidden&&!b.disabled)chrome.webview.postMessage('app-update')},true);" +
                "}");
            Stage("webview-ready");
            web.Navigate(origin);
            await Responses();
        } catch (Exception ex) { if (!quit) Fail("launch-" + ex.GetType().Name + "-" + ex.HResult); }
    }

    private async Task Responses() {
        while (!quit) {
            var line = await server.StandardOutput.ReadLineAsync();
            if (quit) return;
            if (line == null) {
                if (closing) { Stage("clean-exit"); relaunch = restart && installed && !smoke; End(0); }
                else Fail("backend-stopped");
                return;
            }
            if (line.StartsWith("document ", StringComparison.Ordinal)) {
                if (smoke || closing || !ready || browser.CoreWebView2.Source != origin) continue;
                string result = line.Substring(9);
                if (result == "null") {
                    MessageBox.Show(this, "Could not open this file. Check its path and the selected project folder.", Title);
                } else if (result.StartsWith("{", StringComparison.Ordinal)) {
                    await browser.CoreWebView2.ExecuteScriptAsync("window.kestirView(" + result + ")");
                }
            } else if (line.StartsWith("folder ", StringComparison.Ordinal)) {
                picking = false;
                await browser.CoreWebView2.ExecuteScriptAsync("window.kestirFolderChosen(" + line.Substring(7) + ")");
            } else if (line == "busy") {
                closing = false;
                if (smoke) { Fail("still-busy"); return; }
                restart = false;
                if (installed) SetState("restart");
                MessageBox.Show(this, "A task is running. Wait for it to finish or stop it before closing.", Title);
            } else if (line == "update available") {
                if (smoke || updating || installed) continue;
                idle = "available";
                if (!prompting && !checking) SetState(idle);
            } else if (line == "update hidden" || line == "update failed") {
                if (installed) continue;
                bool failed = updating && line == "update failed";
                updating = false;
                consent = false;
                idle = failed ? "failed" : "hidden";
                if (!prompting && !checking) SetState(idle);
                if (failed) MessageBox.Show(this, "The update could not be built, verified or installed. Your current installation is unchanged. You can try again.", Title);
            } else if (line == "update ready") {
                if (smoke || installed || !updating) continue;
                updating = false;
                installed = true;
                idle = "restart";
                // Consent to update and restart was given in the native prompt. No second prompt.
                if (consent) { consent = false; Restart(); } else SetState(idle);
            }
        }
    }

    // Only a fixed state name reaches the page.
    private async void SetState(string next) {
        if (!States.IsMatch(next ?? "")) return;
        state = next;
        if (smoke || quit || !ready) return;
        try {
            await browser.CoreWebView2.ExecuteScriptAsync(
                "window.kestir&&window.kestir.updateState&&window.kestir.updateState('" + state + "')");
        } catch (Exception) {}
    }

    // Reached only from a trusted click message. The native prompt below is the only authorization.
    private async void UpdateRequested() {
        if (smoke || quit || closing || picking || checking || prompting || updating || !ready) return;
        if (idle == "restart") { AskRestart(); return; }
        if (idle != "available" && idle != "failed") return;
        prompting = true;
        SetState("waiting");
        bool yes;
        try {
            yes = MessageBox.Show(this, "An update for KESTIR CODE is available. Install it now and restart KESTIR CODE when it is ready?\n\n" +
                                  "Your drafts are saved first. The previous version stays installed.", Title,
                                  MessageBoxButtons.OKCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.OK;
        } finally { prompting = false; }
        if (quit) return;
        if (!yes || closing || picking || checking || updating || (idle != "available" && idle != "failed")) { SetState(idle); return; }
        checking = true;
        SetState("saving");
        try {
            if (await ReadyForUpdate()) {
                if (quit || closing || installed || (idle != "available" && idle != "failed")) { SetState(idle); return; }
                updating = true;
                consent = true;
                SetState("preparing");
                server.StandardInput.WriteLine("prepare-update");
                return;
            }
            SetState(idle);
            MessageBox.Show(this, "Close any dialogs, send or remove attachments and make sure your drafts are saved.", Title);
        } catch (Exception) {
            updating = false;
            consent = false;
            if (!quit) { idle = "failed"; SetState(idle); }
        } finally {
            checking = false;
        }
    }

    private void AskRestart() {
        prompting = true;
        SetState("waiting");
        bool yes;
        try {
            yes = MessageBox.Show(this, "The update requires restarting the app. Restart KESTIR CODE now?", Title,
                                  MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        } finally { prompting = false; }
        if (quit) return;
        if (yes) Restart(); else SetState("restart");
    }

    // The usual safe close (drafts, dialogs, running tasks). Only its clean end relaunches.
    private void Restart() {
        if (quit || closing || picking || checking || prompting || !installed) { SetState("restart"); return; }
        restart = true;
        SetState("saving");
        Close();
    }

    // ExecuteScriptAsync does not await a JavaScript Promise. Poll only its settled boolean.
    private async Task<bool> ReadyForUpdate() {
        var web = browser.CoreWebView2;
        await web.ExecuteScriptAsync("window.kestirClose=null; window.kestir.readyForUpdate().then(x=>window.kestirClose=x).catch(()=>window.kestirClose=false); void 0");
        for (int i=0; i<80; i++) {
            await Task.Delay(75);
            var value = await web.ExecuteScriptAsync("window.kestirClose");
            if (value == "true") return true;
            if (value == "false") return false;
        }
        return false;
    }

    private void Message(object sender, CoreWebView2WebMessageReceivedEventArgs e) {
        if (quit || closing || e.Source != origin || browser.CoreWebView2.Source != origin) return;
        string message;
        try { message = e.TryGetWebMessageAsString(); } catch (ArgumentException) { return; }
        if (smoke && message == "verified") { Stage("ui-message-ok"); Close(); return; }
        if (smoke && Regex.IsMatch(message ?? "", "^test-error-(init|cookie|send|reply|switch)$")) {
            Fail(message); return;
        }
        // Exact message only. It can open the native prompt but never authorizes anything itself.
        if (message == "app-update") { if (!smoke) BeginInvoke(new Action(UpdateRequested)); return; }
        if (message != null && message.StartsWith(documentGate, StringComparison.Ordinal)) {
            if (smoke || !ready || picking || checking || prompting || message.Length > 8192) return;
            string body = message.Substring(documentGate.Length);
            if (body.Contains("\r") || body.Contains("\n")) return;
            body = Regex.Replace(body, @"[^\x00-\x7f]", m => "\\u" + ((int)m.Value[0]).ToString("x4"));
            try { server.StandardInput.WriteLine("document " + body); } catch (IOException) { Fail("document"); }
            return;
        }
        if (message != "choose" || picking || smoke) return;
        picking = true;
        using (var picker = new FolderBrowserDialog()) {
            picker.Description = "Select a project folder";
            picker.ShowNewFolderButton = true;
            var chosen = picker.ShowDialog(this) == DialogResult.OK ? picker.SelectedPath : null;
            // Console code pages must never alter Unicode paths.
            var payload = json.Serialize(new { folder = chosen });
            payload = Regex.Replace(payload, @"[^\x00-\x7f]", m => "\\u" + ((int)m.Value[0]).ToString("x4"));
            try { server.StandardInput.WriteLine(payload); } catch (IOException) { Fail("picker"); }
        }
    }

    private async void Loaded(object sender, CoreWebView2NavigationCompletedEventArgs e) {
        if (quit || browser.CoreWebView2.Source != origin) return;
        try {
            if (!e.IsSuccess) { Fail("navigation"); return; }
            string ok = await browser.CoreWebView2.ExecuteScriptAsync(
                "!!(window.kestir && window.kestirWindows && document.querySelector('#machine option:checked')?.text==='PC')");
            if (ok != "true") { Fail("page"); return; }
            ready = true;
            Stage("page-ready");
            if (!smoke) { deadline.Stop(); SetState(state); return; }
            await browser.CoreWebView2.ExecuteScriptAsync(@"(async()=>{
                let phase='init';
                try {
                    const get=id=>document.getElementById(id);
                    const wait=async fn=>{for(let i=0;i<100;i++){if(fn())return;await new Promise(r=>setTimeout(r,80))}throw Error()};
                    await wait(()=>modelsLoaded && !draftLoad && !get('message').disabled && !get('message').readOnly &&
                        get('provider-trigger') && get('choose-folder'));
                    phase='cookie';
                    if (document.cookie.includes('kestir=') || get('machine').length!==1) throw Error();
                    phase='send';
                    get('message').value='Application check';
                    get('message').dispatchEvent(new Event('input',{bubbles:true}));
                    await wait(()=>!get('send').disabled);
                    get('send').click();
                    phase='reply';
                    await wait(()=>window.kestir.active);
                    // An occluded WebView can pause normal polling while this test window is invisible.
                    await window.kestir.reload();
                    await wait(()=>document.body.innerText.includes('KESTIR-WINDOWS-OK'));
                    phase='switch';
                    get('provider').value='claude';
                    get('provider').dispatchEvent(new Event('change',{bubbles:true}));
                    await wait(()=>get('provider').value==='claude' && !get('model').hidden);
                    await window.kestir.flushDrafts();
                    const item=await window.kestir.api('chats/'+window.kestir.active);
                    if (item.provider!=='claude' || item.messages.length!==1) throw Error();
                    chrome.webview.postMessage('verified');
                } catch(e) { chrome.webview.postMessage('test-error-'+phase) }
            })()");
        } catch (Exception) { Fail("page-load"); }
    }

    private async void RequestClose(object sender, FormClosingEventArgs e) {
        if (quit) return;
        e.Cancel = true;
        if (closing || picking || checking || prompting) return;
        closing = true;
        if (!ready) { BeginInvoke(new Action(() => End(0))); return; }
        try {
            if (await ReadyForUpdate()) { server.StandardInput.WriteLine("quit"); return; }
            closing = false;
            if (smoke) { Fail("drafts"); return; }
            restart = false;
            if (installed) SetState("restart");
            MessageBox.Show(this, "Close any dialogs, send or remove attachments and make sure your drafts are saved.", Title);
        } catch (Exception) { if (!quit) Fail("close"); }
    }
}
