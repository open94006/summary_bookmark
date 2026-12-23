// BookMark. 的 Mac App：原生視窗（WKWebView）包住本機的 Flask 網站。
// 開啟時：後端沒在跑就用專案的 .venv 啟動，Ollama 沒開就叫它起來；關閉時只停掉自己啟動的後端。
// 專案路徑在打包時寫進 Info.plist 的 BookMarkRoot（見 build.sh），所以搬動專案資料夾後要重新打包。
import Cocoa
import WebKit

let port = 5050
let home = URL(string: "http://127.0.0.1:\(port)/")!

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var server: Process?          // 只有自己啟動的才會有值
    let status = NSTextField(labelWithString: "正在啟動…")

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        buildWindow()
        startOllamaIfNeeded()
        startServerIfNeeded()
        waitForServer(tries: 60)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        server?.terminate()
    }

    // MARK: - 視窗

    func buildWindow() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()     // localStorage（深淺色、模型選擇）會留著
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.isHidden = true

        status.font = .systemFont(ofSize: 14)
        status.textColor = .secondaryLabelColor
        status.alignment = .center

        let content = NSView()
        for v in [webView!, status] as [NSView] {
            v.translatesAutoresizingMaskIntoConstraints = false
            content.addSubview(v)
        }
        NSLayoutConstraint.activate([
            webView.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            webView.topAnchor.constraint(equalTo: content.topAnchor),
            webView.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            status.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            status.centerYAnchor.constraint(equalTo: content.centerYAnchor),
            status.widthAnchor.constraint(lessThanOrEqualTo: content.widthAnchor, constant: -48),
        ])

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "BookMark."
        window.minSize = NSSize(width: 380, height: 520)
        window.contentView = content
        window.center()
        window.setFrameAutosaveName("BookMarkMain")   // 記住上次的位置與大小
        window.makeKeyAndOrderFront(nil)
    }

    // 沒有 Edit 選單的話，網頁裡的輸入框不能 ⌘C / ⌘V
    func buildMenu() {
        let main = NSMenu()
        func add(_ title: String, _ items: [NSMenuItem]) {
            let item = NSMenuItem()
            let menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            item.submenu = menu
            main.addItem(item)
        }
        func item(_ title: String, _ action: Selector?, _ key: String, _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            return i
        }
        add("BookMark.", [
            item("關於 BookMark.", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""),
            .separator(),
            item("隱藏 BookMark.", #selector(NSApplication.hide(_:)), "h"),
            item("結束 BookMark.", #selector(NSApplication.terminate(_:)), "q"),
        ])
        add("編輯", [
            item("復原", Selector(("undo:")), "z"),
            item("重做", Selector(("redo:")), "z", [.command, .shift]),
            .separator(),
            item("剪下", #selector(NSText.cut(_:)), "x"),
            item("拷貝", #selector(NSText.copy(_:)), "c"),
            item("貼上", #selector(NSText.paste(_:)), "v"),
            item("全選", #selector(NSText.selectAll(_:)), "a"),
        ])
        add("顯示方式", [
            item("聊天室", #selector(goChat), "1"),
            item("書籤庫", #selector(goLibrary), "2"),
            .separator(),
            item("重新載入", #selector(reload), "r"),
            item("上一頁", #selector(goBack), "["),
        ])
        add("視窗", [
            item("縮到最小", #selector(NSWindow.miniaturize(_:)), "m"),
            item("關閉", #selector(NSWindow.performClose(_:)), "w"),
        ])
        NSApp.mainMenu = main
    }

    @objc func goChat() { webView.load(URLRequest(url: home)) }
    @objc func goLibrary() { webView.load(URLRequest(url: home.appendingPathComponent("library"))) }
    @objc func reload() { if webView.isHidden { waitForServer(tries: 60) } else { webView.reload() } }
    @objc func goBack() { webView.goBack() }

    // MARK: - 後端

    var root: URL {
        URL(fileURLWithPath: Bundle.main.object(forInfoDictionaryKey: "BookMarkRoot") as? String ?? "")
    }

    func reachable(_ url: URL) -> Bool {
        var req = URLRequest(url: url, timeoutInterval: 1)
        req.httpMethod = "HEAD"
        let done = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: req) { _, res, _ in ok = res != nil; done.signal() }.resume()
        done.wait()
        return ok
    }

    func startServerIfNeeded() {
        if reachable(home) { return }                 // 已經有人開著（例如終端機的 flask run）就直接用
        let python = root.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            return fail("找不到 \(python.path)\n請先在專案資料夾建立 .venv 並安裝 requirements.txt，再重新打包 App。")
        }
        let p = Process()
        p.executableURL = python
        p.arguments = ["-m", "flask", "--app", "app", "run", "--host", "127.0.0.1", "--port", "\(port)"]
        p.currentDirectoryURL = root
        // 紀錄檔：~/Library/Logs/BookMark.log（後端出錯時看這裡）
        let log = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/BookMark.log")
        FileManager.default.createFile(atPath: log.path, contents: nil)
        if let h = try? FileHandle(forWritingTo: log) { p.standardOutput = h; p.standardError = h }
        do { try p.run(); server = p } catch { fail("後端啟動失敗：\(error.localizedDescription)") }
    }

    func startOllamaIfNeeded() {
        if reachable(URL(string: "http://127.0.0.1:11434/")!) { return }
        let app = URL(fileURLWithPath: "/Applications/Ollama.app")
        if FileManager.default.fileExists(atPath: app.path) {
            let c = NSWorkspace.OpenConfiguration(); c.activates = false
            NSWorkspace.shared.openApplication(at: app, configuration: c)
            return
        }
        // Homebrew 裝的指令列版本：背景跑 ollama serve，關掉 App 也繼續跑（其他程式可能也在用）。
        // 兩個都找不到的話，聊天室會在送出時顯示「連不上 Ollama」
        for path in ["/opt/homebrew/bin/ollama", "/usr/local/bin/ollama"] where FileManager.default.isExecutableFile(atPath: path) {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: path)
            p.arguments = ["serve"]
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            try? p.run()
            return
        }
    }

    func waitForServer(tries: Int) {
        status.stringValue = "正在啟動…"
        DispatchQueue.global().async {
            for _ in 0..<tries {
                if self.reachable(home) {
                    return DispatchQueue.main.async {
                        self.webView.load(URLRequest(url: home))
                        self.webView.isHidden = false
                        self.status.isHidden = true
                    }
                }
                if let s = self.server, !s.isRunning { break }
                Thread.sleep(forTimeInterval: 0.5)
            }
            DispatchQueue.main.async { self.fail("後端沒有回應。紀錄檔在 ~/Library/Logs/BookMark.log，修好後按 ⌘R 重試。") }
        }
    }

    func fail(_ message: String) {
        status.stringValue = message
        status.isHidden = false
        webView.isHidden = true
    }

    // MARK: - 網頁行為

    // 本機頁面留在 App 裡；外部網址（書籤標題、引用來源）交給預設瀏覽器
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, !["127.0.0.1", "localhost"].contains(host) {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    // target="_blank" 的連結
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // 書籤庫「匯入書籤檔」的 <input type="file">
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    // 書籤庫「確定刪除這筆？」的 confirm()
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "確定")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    // 後端掛掉時（例如被終端機關掉）顯示原因，不要停在白畫面
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        fail("連不上後端：\(error.localizedDescription)\n按 ⌘R 重試。")
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.activate(ignoringOtherApps: true)
app.run()
