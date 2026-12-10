import os
import time
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

# ================= 讀取設定資訊 =================
BOOKING_URL = "https://calendar.app.google/Kc8zm4sf8hG1TdFg7"
USER_FIRST_NAME = os.environ.get("USER_FIRST_NAME", "")
USER_LAST_NAME = os.environ.get("USER_LAST_NAME", "")
USER_EMAIL = os.environ.get("USER_EMAIL", "")
PREFERRED_TIME = os.environ.get("PREFERRED_TIME", "")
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

def run_booking():
    if is_already_booked_this_week():
        return

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="zh-TW", timezone_id="Asia/Taipei")
        page = context.new_page()

        print("[步驟 1] 預先載入預約網頁...")
        page.goto(BOOKING_URL, wait_until="networkidle")

        wait_until_10am()

        print("[步驟 2] 重新整理頁面取得最新開放時段...")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1000)

        print("[步驟 3] 尋找可預約時段...")
        time_buttons = page.locator("button").filter(has_text=":")
        
        if PREFERRED_TIME:
            target_btn = time_buttons.filter(has_text=PREFERRED_TIME).first
        else:
            target_btn = time_buttons.first

        if target_btn.count() == 0:
            print("[失敗] 畫面上找不到任何可預約的時段按鈕。")
            browser.close()
            return

        selected_text = target_btn.inner_text().replace("\n", " ")
        print(f"[步驟 4] 點擊時段：{selected_text}")
        target_btn.click()
        page.wait_for_timeout(1500)

        print("[步驟 5] 填寫姓氏、名字與公務信箱...")
        inputs = page.locator("input[type='text'], input[type='email']")
        count = inputs.count()
        
        if count >= 3:
            # 依照截圖中文介面順序：第1格「姓氏」、第2格「名字」、第3格「電子郵件地址」
            inputs.nth(0).fill(USER_LAST_NAME)
            inputs.nth(1).fill(USER_FIRST_NAME)
            inputs.nth(2).fill(USER_EMAIL)
        elif count == 2:
            inputs.nth(0).fill(f"{USER_LAST_NAME}{USER_FIRST_NAME}")
            inputs.nth(1).fill(USER_EMAIL)
        else:
            print(f"[異常] 偵測到的輸入框數量不符預期 ({count} 個)。")
            browser.close()
            return

        # 截圖留存，方便驗證填寫結果
        page.screenshot(path="test_preview.png")

        if DRY_RUN:
            print("🧪 [測試完成] 已成功填入資料並停留在此畫面，未點擊「預約」按鈕！")
            print(f"填寫內容確認 -> 姓氏：{inputs.nth(0).input_value()} / 名字：{inputs.nth(1).input_value()} / 信箱：{inputs.nth(2).input_value()}")
            browser.close()
            return

        print("[步驟 6] 送出預約表單...")
        submit_btn = page.locator("button").filter(has_text="預約").or_(
                     page.locator("button").filter(has_text="Book")).last
        
        if submit_btn.count() > 0:
            submit_btn.click()
            page.wait_for_timeout(3000)
            
            page_content = page.content()
            if "已確認" in page_content or "Confirmed" in page_content or "預約成功" in page_content:
                print("🎉 [成功] 預約已確認！")
                mark_as_booked()
            else:
                print("⚠️ [未知狀態] 已點擊送出，但未偵測到明確的「已確認」字樣。")
        else:
            print("[失敗] 找不到送出預約的按鈕。")

        browser.close()

if __name__ == "__main__":
    run_booking()