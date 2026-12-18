// 產生 App 圖示（1024×1024 PNG）：米白底、墨色「B」加珊瑚色句點，色碼同 static/tokens.css
// 用法：swift icon.swift out.png
import AppKit

let size: CGFloat = 1024
let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
// macOS 圖示的格線：內容約 824px、圓角約 185px，四周留白
let rect = NSRect(x: 100, y: 100, width: 824, height: 824)
NSColor(srgbRed: 0xf7/255, green: 0xf5/255, blue: 0xef/255, alpha: 1).setFill()
NSBezierPath(roundedRect: rect, xRadius: 185, yRadius: 185).fill()
NSColor(srgbRed: 0x1f/255, green: 0x1d/255, blue: 0x1a/255, alpha: 0.12).setStroke()
let border = NSBezierPath(roundedRect: rect.insetBy(dx: 1, dy: 1), xRadius: 184, yRadius: 184)
border.lineWidth = 2
border.stroke()

let font = NSFont.systemFont(ofSize: 560, weight: .bold)
let text = NSMutableAttributedString(string: "B", attributes: [
    .font: font, .foregroundColor: NSColor(srgbRed: 0x1f/255, green: 0x1d/255, blue: 0x1a/255, alpha: 1),
    .kern: -10,
])
text.append(NSAttributedString(string: ".", attributes: [
    .font: font, .foregroundColor: NSColor(srgbRed: 0xd6/255, green: 0x6c/255, blue: 0x5b/255, alpha: 1),
]))
let t = text.size()
text.draw(at: NSPoint(x: (size - t.width) / 2, y: (size - t.height) / 2 - 10))
img.unlockFocus()

let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
