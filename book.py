import os
import time
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

# ================= 讀取設定資訊 =================
BOOKING_URL = "https://calendar.app.google/Kc8zm4sf8hG1TdFg7"
USER_FIRST_NAME = os.environ.get("USER_FIRST_NAME", "謝")
USER_LAST_NAME = os.environ.get("USER_LAST_NAME", "靜怡")
USER_EMAIL = os.environ.get("USER_EMAIL", "sarah.hsieh@nextlink.com.tw")
# 選填：如果你只想搶特定時間（例如 "14:00" 或 "上午10:00"），可填在這裡；留空代表搶當天第一個看到的時段
PREFERRED_TIME = os.environ.get("PREFERRED_TIME", "16:15")
STATE_FILE = "booking_state.txt"

# 台灣時區 (UTC+8)
TW_TZ = timezone(timedelta(hours=8))

def get_current_week_id():
    now = datetime.now(TW_TZ)
    # 取得「年份-第幾週」，例如 "2026-W50"
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"

def is_already_booked_this_week():
    current_week = get_current_week_id()
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            last_booked = f.read().strip()
            if last_booked == current_week:
                print(f"[跳過] 本週 ({current_week}) 已經預約成功過了，不執行重複預約。")
                return True
    return False

def mark_as_booked():
    current_week = get_current_week_id()
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(current_week)
    print(f"[紀錄] 已將本週 ({current_week}) 標記為預約完成。")

def wait_until_10am():
    now = datetime.now(TW_TZ)
    # 設定目標時間為今天的 10:00:00.150 (多加 0.15 秒確保系統判定絕無提早預約)
    target = now.replace(hour=10, minute=0, second=0, microsecond=150000)
    
    # 如果啟動時已經超過 10:00（例如手動測試，或 GitHub 嚴重延遲超過10分鐘），則直接執行
    if now >= target:
        print(f"[時間檢查] 目前時間 {now.strftime('%H:%M:%S')} 已過 10:00，立即開始執行。")
        return

    wait_seconds = (target - now).total_seconds()
    # 安全機制：如果距離 10 點超過 30 分鐘（代表非預期時間觸發），為避免提早預約直接中止
    if wait_seconds > 1800:
        print("[安全中止] 距離 10:00 還有超過 30 分鐘，停止執行以防違規提早預約。")
        exit(0)

    print(f"[精準等待] 目前 {now.strftime('%H:%M:%S')}，等待 {wait_seconds:.2f} 秒至 10:00:00...")
    time.sleep(wait_seconds)
    print(f"[開始搶位] 時間到！目前精準時間：{datetime.now(TW_TZ).strftime('%H:%M:%S.%f')}")

def run_booking():
    if is_already_booked_this_week():
        return

    with sync_playwright() as p:
        # 啟動無頭 Chrome 瀏覽器
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="zh-TW", timezone_id="Asia/Taipei")
        page = context.new_page()

        print("[步驟 1] 預先載入預約網頁...")
        page.goto(BOOKING_URL, wait_until="networkidle")

        # 精準等待到 10:00:00
        wait_until_10am()

        print("[步驟 2] 10:00 整重新整理頁面取得最新開放時段...")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1000) # 等待 1 秒讓時段按鈕完全渲染

        # 尋找時段按鈕 (Google Calendar 預約按鈕通常包含時間格式如 :00 或 :30)
        print("[步驟 3] 尋找可預約時段...")
        time_buttons = page.locator("button").filter(has_text=":")
        
        if PREFERRED_TIME:
            target_btn = time_buttons.filter(has_text=PREFERRED_TIME).first
        else:
            target_btn = time_buttons.first

        if target_btn.count() == 0:
            print("[失敗] 畫面上找不到任何可預約的時段按鈕（可能尚未開放或已額滿）。")
            browser.close()
            return

        selected_text = target_btn.inner_text().replace("\n", " ")
        print(f"[步驟 4] 點擊時段：{selected_text}")
        target_btn.click()
        page.wait_for_timeout(1500) # 等待表單彈出

        # 自動填寫表單欄位 (相容中文與英文介面)
        print("[步驟 5] 填寫個人資料與公務信箱...")
        inputs = page.locator("input[type='text'], input[type='email']")
        count = inputs.count()
        
        if count >= 3:
            # 常見格式：名字 (First name)、姓氏 (Last name)、電子郵件 (Email)
            inputs.nth(0).fill(USER_FIRST_NAME)
            inputs.nth(1).fill(USER_LAST_NAME)
            inputs.nth(2).fill(USER_EMAIL)
        elif count == 2:
            # 常見格式：全名 (Full name)、電子郵件 (Email)
            inputs.nth(0).fill(f"{USER_LAST_NAME}{USER_FIRST_NAME}")
            inputs.nth(1).fill(USER_EMAIL)
        else:
            print(f"[異常] 偵測到的輸入框數量不符預期 ({count} 個)，請檢查網頁結構。")
            browser.close()
            return

        # 尋找「預約 / Book」送出按鈕
        print("[步驟 6] 送出預約表單...")
        submit_btn = page.locator("button").filter(has_text="預約").or_(
                     page.locator("button").filter(has_text="Book")).last
        
        if submit_btn.count() > 0:
            submit_btn.click()
            page.wait_for_timeout(3000) # 等待 3 秒確認送出結果
            
            # 檢查畫面是否出現確認字樣
            page_content = page.content()
            if "已確認" in page_content or "Confirmed" in page_content or "預約成功" in page_content:
                print("🎉 [成功] 預約已確認！")
                mark_as_booked()
            else:
                print("⚠️ [未知狀態] 已點擊送出，但未偵測到明確的「已確認」字樣，請至信箱確認是否收到通知。")
        else:
            print("[失敗] 找不到送出預約的按鈕。")

        browser.close()

if __name__ == "__main__":
    run_booking()