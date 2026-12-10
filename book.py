import os
import re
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

def convert_tw_time_to_page_time(page, tw_time_str):
    if not tw_time_str:
        return ""
    
    page_text = page.inner_text("body")
    gmt_match = re.search(r'\(GMT([+-])(\d{2}):(\d{2})\)', page_text)
    if not gmt_match:
        return tw_time_str

    sign = 1 if gmt_match.group(1) == '+' else -1
    page_offset_mins = sign * (int(gmt_match.group(2)) * 60 + int(gmt_match.group(3)))
    diff_mins = page_offset_mins - (8 * 60)

    time_match = re.match(r'^(上午|下午)?(\d{1,2}):(\d{2})$', tw_time_str)
    if not time_match:
        return tw_time_str

    period, h_str, m_str = time_match.groups()
    hour = int(h_str)
    minute = int(m_str)

    if period == '下午' and hour != 12:
        hour += 12
    elif period == '上午' and hour == 12:
        hour = 0

    total_mins = (hour * 60 + minute + diff_mins) % (24 * 60)
    local_h = total_mins // 60
    local_m = total_mins % 60

    local_period = '下午' if local_h >= 12 else '上午'
    local_h12 = 12 if local_h % 12 == 0 else local_h % 12
    converted_str = f"{local_period}{local_h12}:{local_m:02d}"
    
    print(f"[動態時區換算] 網頁為 GMT{gmt_match.group(1)}{gmt_match.group(2)}:{gmt_match.group(3)}，已將台灣時間「{tw_time_str}」換算為「{converted_str}」")
    return converted_str

def human_type_field(page, locator, text):
    """模擬真人點擊、清空、逐字敲擊鍵盤並按 Tab 觸發 Google 表單驗證"""
    locator.click()
    page.wait_for_timeout(150)
    locator.fill("")
    locator.press_sequentially(text, delay=40)
    page.wait_for_timeout(150)
    page.keyboard.press("Tab")
    page.wait_for_timeout(150)

def annotate_taiwan_time_on_modal(page):
    js_code = r"""() => {
        const dialog = document.querySelector('[role="dialog"]');
        if (!dialog) return;

        const elements = Array.from(dialog.querySelectorAll('div, p, span'));
        const tzEl = elements.find(el => el.innerText && el.innerText.includes('(GMT') && el.children.length === 0);
        if (!tzEl) return;

        const container = tzEl.parentElement;
        const fullText = container.innerText;

        const match = fullText.match(/(\d+)月\s*(\d+)日.*?·\s*(上午|下午)(\d+):(\d+)/);
        const gmtMatch = fullText.match(/\(GMT([+-])(\d{2}):(\d{2})\)/);
        let twLabelText = "【台灣時間】換算中";

        if (match && gmtMatch) {
            const month = parseInt(match[1], 10);
            const day = parseInt(match[2], 10);
            const period = match[3];
            let hour = parseInt(match[4], 10);
            const minute = parseInt(match[5], 10);

            if (period === '下午' && hour !== 12) hour += 12;
            if (period === '上午' && hour === 12) hour = 0;

            const sign = gmtMatch[1] === '+' ? 1 : -1;
            const pageOffsetMins = sign * (parseInt(gmtMatch[2], 10) * 60 + parseInt(gmtMatch[3], 10));
            const diffMins = (8 * 60) - pageOffsetMins;

            const year = new Date().getFullYear();
            const dt = new Date(year, month - 1, day, hour, minute + diffMins);
            const endDt = new Date(dt.getTime() + 30 * 60000);

            const days = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];
            const formatTime = (d) => {
                const h = d.getHours();
                const m = d.getMinutes().toString().padStart(2, '0');
                const p = h >= 12 ? '下午' : '上午';
                const h12 = h % 12 === 0 ? 12 : h % 12;
                return `${p}${h12}:${m}`;
            };

            twLabelText = `【台灣時間】${dt.getMonth() + 1}月 ${dt.getDate()}日 (${days[dt.getDay()]}) · ${formatTime(dt)} - ${formatTime(endDt)} (GMT+08:00)`;
        }

        const badge = document.createElement('div');
        badge.innerText = twLabelText;
        badge.style.color = '#d93025';
        badge.style.fontWeight = 'bold';
        badge.style.fontSize = '13px';
        badge.style.marginTop = '6px';
        badge.style.padding = '4px 8px';
        badge.style.backgroundColor = '#fce8e6';
        badge.style.borderRadius = '4px';
        container.appendChild(badge);
    }"""
    page.evaluate(js_code)

def run_booking():
    if is_already_booked_this_week():
        return

    with sync_playwright() as p:
        # 加入反自動化偵測參數，避免 Google 擋掉 headless 瀏覽器送出
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(
            locale="zh-TW",
            timezone_id="Asia/Taipei",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            extra_http_headers={"Accept-Language": "zh-TW,zh;q=0.9"}
        )
        page = context.new_page()

        print("[步驟 1] 預先載入預約網頁...")
        page.goto(BOOKING_URL, wait_until="networkidle")

        wait_until_10am()

        print("[步驟 2] 重新整理頁面取得最新開放時段...")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(1500)

        print("[步驟 3] 尋找可預約時段...")
        time_buttons = page.locator("button").filter(has_text=":")
        total_slots = time_buttons.count()
        
        all_times = [time_buttons.nth(i).inner_text().strip() for i in range(total_slots)]
        print(f"目前畫面上共有 {total_slots} 個可預約時段：{all_times}")

        if total_slots == 0:
            print("[失敗] 畫面上沒有任何可預約的時段（可能尚未開放或已全數額滿）。")
            page.screenshot(path="test_preview.png")
            browser.close()
            return

        target_local_time = convert_tw_time_to_page_time(page, PREFERRED_TIME)

        target_btn = None
        if target_local_time:
            preferred_matches = time_buttons.filter(has_text=target_local_time)
            if preferred_matches.count() > 0:
                print(f"🎯 找到指定時段：{target_local_time}（對應台灣時間 {PREFERRED_TIME}）")
                target_btn = preferred_matches.first
            else:
                print(f"⚠️ 指定時段「{target_local_time}」目前已無名額，自動改搶畫面上第一個可用時段...")
                target_btn = time_buttons.first
        else:
            target_btn = time_buttons.first

        selected_text = target_btn.inner_text().replace("\n", " ")
        print(f"[步驟 4] 點擊時段：{selected_text}")
        target_btn.click()
        page.wait_for_timeout(1500)

        print("[步驟 5] 模擬真人逐字填寫姓氏、名字與公務信箱...")
        dialog = page.locator('[role="dialog"]')
        inputs = dialog.locator("input[type='text'], input[type='email']")
        count = inputs.count()
        
        if count >= 3:
            human_type_field(page, inputs.nth(0), USER_LAST_NAME)
            human_type_field(page, inputs.nth(1), USER_FIRST_NAME)
            human_type_field(page, inputs.nth(2), USER_EMAIL)
        elif count == 2:
            human_type_field(page, inputs.nth(0), f"{USER_LAST_NAME}{USER_FIRST_NAME}")
            human_type_field(page, inputs.nth(1), USER_EMAIL)
        else:
            print(f"[異常] 偵測到的輸入框數量不符預期 ({count} 個)。")
            page.screenshot(path="test_preview.png")
            browser.close()
            return

        if DRY_RUN:
            annotate_taiwan_time_on_modal(page)
            page.screenshot(path="test_preview.png")
            print("🧪 [測試完成] 已成功填入資料並停留在此畫面，未點擊「預約」按鈕！")
            browser.close()
            return

        print("[步驟 6] 送出預約表單...")
        submit_btn = dialog.locator("button").filter(has_text=re.compile(r"^(預約|Book)$")).last
        
        if submit_btn.count() > 0:
            submit_btn.focus()
            page.wait_for_timeout(200)
            submit_btn.click()
            print("[等待回應] 已點擊送出按鈕，等待 5 秒確認結果...")
            page.wait_for_timeout(5000)
            
            # 若彈出視窗還沒關閉，嘗試補按一次 Enter 鍵送出
            if dialog.is_visible():
                print("[補送確認] 視窗仍開啟，嘗試按 Enter 鍵觸發送出...")
                page.keyboard.press("Enter")
                page.wait_for_timeout(4000)
            
            page.screenshot(path="test_preview.png")
            
            page_content = page.content()
            if "已確認" in page_content or "Confirmed" in page_content or "預約成功" in page_content or not dialog.is_visible():
                print("🎉 [成功] 預約已送出並確認！")
                mark_as_booked()
            else:
                print("⚠️ [未知狀態] 已點擊送出，但視窗仍未關閉，請下載 test_preview.png 查看畫面！")
        else:
            print("[失敗] 在彈出視窗中找不到送出預約的按鈕。")
            page.screenshot(path="test_preview.png")

        browser.close()

if __name__ == "__main__":
    run_booking()
