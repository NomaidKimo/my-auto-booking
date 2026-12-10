import os
import time
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

# ================= 讀取設定資訊 =================
BOOKING_URL = "https://calendar.app.google/Kc8zm4sf8hG1TdFg7"
USER_FIRST_NAME = os.environ.get("USER_FIRST_NAME", "")
USER_LAST_NAME = os.environ.get("USER_LAST_NAME", "")
USER_EMAIL = os.environ.get("USER_EMAIL", "")
PREFERRED_TIME = os.environ.get("PREFERRED_TIME", "").strip()
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"
STATE_FILE = "booking_state.txt"

TW_TZ = timezone(timedelta(hours=8))

def get_current_week_id():
    now = datetime.now(TW_TZ)
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"

def is_already_booked_this_week():
    if DRY_RUN:
        return False
    current_week = get_current_week_id()
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            if f.read().strip() == current_week:
                print(f"[跳過] 本週 ({current_week}) 已預約成功過，不重複預約。")
                return True
    return False

def mark_as_booked():
    current_week = get_current_week_id()
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(current_week)
    print(f"[紀錄] 已將本週 ({current_week}) 標記為預約完成。")

def wait_until_10am():
    if DRY_RUN:
        print("[測試模式] 略過 10:00 倒數等待，直接測試填表流程。")
        return

    now = datetime.now(TW_TZ)
    target = now.replace(hour=10, minute=0, second=0, microsecond=200000)
    
    if now >= target:
        print(f"[時間檢查] 目前 {now.strftime('%H:%M:%S')} 已過 10:00，立即執行。")
        return

    wait_seconds = (target - now).total_seconds()
    if wait_seconds > 1800:
        print("[安全中止] 距離 10:00 超過 30 分鐘，停止執行以防提早預約。")
        exit(0)

    print(f"[精準等待] 目前 {now.strftime('%H:%M:%S')}，等待 {wait_seconds:.2f} 秒至 10:00:00...")
    time.sleep(wait_seconds)
    print(f"[開始搶位] 時間到！精準時間：{datetime.now(TW_TZ).strftime('%H:%M:%S.%f')}")

def annotate_taiwan_time_on_modal(page):
    # 在彈出視窗的美國時間下方，自動換算並插入紅色醒目的台灣時間標示
    page.evaluate("""() => {
        const dialog = document.querySelector('[role="dialog"]');
        if (!dialog) return;

        // 尋找包含 GMT 的時間段落
        const elements = Array.from(dialog.querySelectorAll('div, p, span'));
        const tzEl = elements.find(el => el.innerText && el.innerText.includes('(GMT') && el.children.length === 0);
        if (!tzEl) return;

        const container = tzEl.parentElement;
        const fullText = container.innerText;

        // 解析月份、日期與時間 (例如: 12月 11日 (星期五) · 上午3:15 - 3:45)
        const match = fullText.match(/(\\d+)月\\s*(\\d+)日.*?·\\s*(上午|下午)(\\d+):(\\d+)/);
        let twLabelText = "對應台灣時間：請依主機時間 +13 小時 (EST) 或 +16 小時 (PST) 換算";

        if (match) {
            const month = parseInt(match[1], 10);
            const day = parseInt(match[2], 10);
            const period = match[3];
            let hour = parseInt(match[4], 10);
            const minute = parseInt(match[5], 10);

            if (period === '下午' && hour !== 12) hour += 12;
            if (period === '上午' && hour === 12) hour = 0;

            // 判斷美東 (-05:00 -> +13h) 或美西 (-08:00 -> +16h)
            let offsetHours = 13;
            if (fullText.includes('GMT-08:00')) offsetHours = 16;
            else if (fullText.includes('GMT-07:00')) offsetHours = 15;
            else if (fullText.includes('GMT-06:00')) offsetHours = 14;
            else if (fullText.includes('GMT-05:00')) offsetHours = 13;
            else if (fullText.includes('GMT-04:00')) offsetHours = 12;

            const year = new Date().getFullYear();
            const dt = new Date(year, month -
