"""WeChat-only menu bar helper. The main thread owns all frame and label state."""
import threading
import time
from collections import OrderedDict

import AppKit as A
import objc
from Foundation import NSObject, NSMakeRect, NSTimer
from PyObjCTools.AppHelper import callAfter

import chat_context
import perception
import userconfig
from apps.registry import frontmost_app
from calibration import Calibration
from inline_tags import BubbleJudge, place, targets


class TagCanvas(A.NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        A.NSRectFillUsingOperation(rect, A.NSCompositingOperationClear)
        for x, y, parts in self.tags:
            for label, color in parts:
                w = round(label.size().width) + 13
                color.setFill()
                A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(x, y, w, 21), 7, 7).fill()
                label.drawAtPoint_((x+6, y+(21-label.size().height)/2))
                x += w + 3


def chips(pair):
    colors = [(0.08, 0.38, 0.34), (0.29, 0.32, 0.53)]
    attrs = {A.NSFontAttributeName: A.NSFont.systemFontOfSize_(11),
             A.NSForegroundColorAttributeName: A.NSColor.whiteColor()}
    return [(A.NSAttributedString.alloc().initWithString_attributes_(text, attrs),
             A.NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, .95))
            for text, rgb in zip(pair, colors)]


def geometry(win):
    return win.wid, win.w, win.h


class InlineController(NSObject):
    @objc.python_method
    def setup(self, timing):
        self.settle, self.early, self.stable, self.gap = timing
        self.paused = self.calibrating = self.reading = self.judging = False
        self.asked = self.moving = False
        self.epoch = self.next_read = self.next_batch = 0
        self.window = self.frame = self.model = None
        self.keys = {}
        self.cache = OrderedDict()
        self.history = chat_context.Conversations() if userconfig.get("JEV_HISTORY") == "1" else None
        try:
            self.limit = chat_context.message_limit(userconfig.get("JEV_CONTEXT_MESSAGES") or "8")
        except ValueError:
            self.limit = 8
        self.region = userconfig.get("JEV_MESSAGE_REGION")
        self.editor = userconfig.get("JEV_INPUT_REGION")
        self.panel = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 200, 200), A.NSWindowStyleMaskBorderless |
            A.NSWindowStyleMaskNonactivatingPanel, A.NSBackingStoreBuffered, False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(A.NSColor.clearColor())
        self.panel.setHasShadow_(False)
        self.panel.setLevel_(A.NSFloatingWindowLevel)
        self.panel.setIgnoresMouseEvents_(True)
        self.panel.setHidesOnDeactivate_(False)
        self.canvas = TagCanvas.alloc().init()
        self.canvas.tags = []
        self.panel.setContentView_(self.canvas)
        self.item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        self.item.button().setTitle_("J·")
        menu = A.NSMenu.alloc().init()
        self.status = menu.addItemWithTitle_action_keyEquivalent_("等待微信", None, "")
        self.pause = menu.addItemWithTitle_action_keyEquivalent_("暂停标签", "pauseTags:", "")
        self.pause.setTarget_(self)
        menu.addItemWithTitle_action_keyEquivalent_("屏幕录制权限…", "permissionSettings:", "").setTarget_(self)
        menu.addItemWithTitle_action_keyEquivalent_("校准区域…", "calibrate:", "").setTarget_(self)
        menu.addItemWithTitle_action_keyEquivalent_("退出气泡标签", "terminate:", "q").setTarget_(A.NSApp())
        self.item.setMenu_(menu)

    def permissionSettings_(self, sender):
        url = A.NSURL.URLWithString_("x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")
        A.NSWorkspace.sharedWorkspace().openURL_(url)

    @objc.python_method
    def report(self, message):
        if message != self.status.title():
            self.status.setTitle_(message)
            blocked = message.startswith(("请开启", "窗口尺寸", "读取失败", "判断失败", "未找到"))
            self.item.button().setTitle_("J!" if blocked else "J·")
            print("[气泡标签]", message, flush=True)

    @objc.python_method
    def reset(self, status):
        self.epoch += 1
        self.window = self.frame = None
        self.keys = {}
        self.next_read = 0
        self.panel.orderOut_(None)
        self.report(status)

    def pauseTags_(self, sender):
        self.paused = not self.paused
        self.pause.setTitle_("继续标签" if self.paused else "暂停标签")
        self.reset("已暂停" if self.paused else "等待微信")

    def calibrate_(self, sender):
        from calibration_ui import CalibrationController
        self.reset("正在校准")
        self.calibrating = True
        try:
            self.dialog = CalibrationController.alloc().init().build(
                self.finished, self.region, saved_input=self.editor)
        except (ValueError, OSError) as exc:
            self.status.setTitle_(str(exc))
            self.calibrating = False

    @objc.python_method
    def finished(self, pair, wid):
        if pair:
            self.region, self.editor = [r.serialize() for r in pair]
        self.calibrating = False
        self.reset("已暂停" if self.paused else "等待微信")

    @objc.python_method
    def follow(self):
        if self.paused or self.calibrating:
            return False
        if getattr(frontmost_app(), "key", None) != "wechat":
            if self.window:
                self.reset("等待微信")
            return False
        # macOS hides window titles until the first screen recording grant.
        if not perception.screen_capture_ok():
            self.reset("请开启屏幕录制权限")
            if not self.asked:
                self.asked = True
                perception.request_screen_capture()
            return False
        win = perception.find_wechat_window(self.window.wid if self.window else None)
        if not win:
            self.reset("未找到微信聊天窗口")
            return False
        if self.window and geometry(win) != geometry(self.window):
            self.reset("窗口变化")
        if win != self.window:
            flip = A.NSScreen.screens()[0].frame().size.height
            self.panel.setFrame_display_(NSMakeRect(win.x, flip-win.y-win.h, win.w, win.h), True)
            self.window = win
        return True

    def tick_(self, timer):
        if not self.follow():
            return
        now = time.monotonic()
        if self.frame and not self.moving:
            self.schedule(now)
        if self.reading or now < self.next_read:
            return
        self.next_read = now + .45
        try:
            region = Calibration.parse(self.region) if self.region else None
            if region and not region.matches(self.window):
                raise ValueError()
        except ValueError:
            self.reset("窗口尺寸变化，请重新校准")
            return
        self.reading = True
        frame = self.frame or {}
        threading.Thread(target=self.read, args=(self.epoch, self.window.wid, region,
                         frame.get("layout"), frame.get("fingerprint")), daemon=True).start()

    @objc.python_method
    def read(self, epoch, wid, region, layout, fingerprint):
        try:
            result = perception.read_conversation(max_messages=100, previous_wid=wid,
                calibration=region, prev_layout=layout, prev_fingerprint=fingerprint,
                on_change=lambda: callAfter(self.hideMoving, epoch))
        except Exception:
            result = None
        callAfter(self.accept, epoch, result)

    @objc.python_method
    def hideMoving(self, epoch):
        if epoch == self.epoch:
            self.moving = True
            self.panel.orderOut_(None)

    @objc.python_method
    def accept(self, epoch, result):
        self.reading = False
        if not self.follow() or epoch != self.epoch:
            return
        if not result or not result["ok"] or result.get("calibration_error"):
            self.reset("读取失败，请检查权限和校准区域")
            return
        self.moving = False
        win = result["window"]
        if (win["wid"], win["w"], win["h"]) != geometry(self.window):
            self.reset("等待窗口稳定")
            return
        if result["unchanged"] or (self.frame and result["messages"] == self.frame["messages"]
                                   and result["chat_title"] == self.frame["chat_title"]):
            if not result["unchanged"]:
                self.frame = result
                self.paint()
            self.quiet += 1
            return
        self.frame = result
        self.changed = time.monotonic()
        self.quiet = 0
        self.pending = True
        title = result.get("chat_title", "")
        messages = result["messages"]
        known = [m for m in messages if m.side in ("them", "me")]
        records = [chat_context.message_record(m) for m in known]
        offset = 0
        if self.history:
            try:
                records, offset = self.history.observe(title, records)
            except (ValueError, OSError):
                self.history = None
        indices = [i for i,m in enumerate(messages) if m.side in ("them", "me")]
        self.keys = {indices[i]: k for i,k in targets(title, known, records, offset, self.limit)}
        self.report("本地判断中…" if self.keys else "等待对方文字消息")
        self.paint()

    @objc.python_method
    def schedule(self, now):
        if self.judging or not self.keys:
            return
        key = next((k for k in reversed(self.keys.values()) if k not in self.cache), None)
        if key is None:
            self.report(f"本地判断完成，显示 {len(self.canvas.tags)} 组标签")
            return
        elapsed = now-self.changed
        if self.pending:
            if now < self.next_batch or (elapsed < self.settle and
                    (elapsed < self.early or self.quiet < self.stable)):
                return
            self.next_batch = now+self.gap
            self.pending = False
        self.judging = True
        threading.Thread(target=self.classify, args=(key,), daemon=True).start()

    @objc.python_method
    def classify(self, key):
        try:
            if self.model is None:
                self.model = BubbleJudge()
            pair = self.model.classify(key)
        except Exception as exc:
            print("本地判断失败", type(exc).__name__, flush=True)
            pair = None
        callAfter(self.complete, key, pair)

    @objc.python_method
    def complete(self, key, pair):
        self.judging = False
        if not self.follow() or key not in self.keys.values():
            return
        if pair is None:
            self.report("判断失败，请检查本地模型")
            self.pending = True
            self.next_batch = time.monotonic()+10
            return
        self.cache[key] = pair
        if len(self.cache) > 256:
            self.cache.popitem(last=False)
        self.paint()

    @objc.python_method
    def paint(self):
        parts = {i: chips(self.cache[k]) for i,k in self.keys.items() if k in self.cache}
        sizes = {i: (sum(round(s.size().width)+13 for s,_ in p)+3, 21) for i,p in parts.items()}
        self.canvas.tags = [(x,y,parts[i]) for i,x,y in place(
            self.frame["messages"], sizes, self.window.w, self.window.h)]
        self.canvas.setNeedsDisplay_(True)
        if self.canvas.tags and not self.moving:
            self.panel.orderFrontRegardless()
        else:
            self.panel.orderOut_(None)
