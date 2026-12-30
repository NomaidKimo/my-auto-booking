import os
import re
import time
import urllib.request
from email.utils import parsedate_to_datetime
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

def get_google_time_offset():
    """向 Google 伺服器取得時間標頭，計算 (Google時間 - 本機時間) 的秒數偏移"""
    try:
        req = urllib.request.Request("https://www.google.com", method="HEAD")
        t_start = time.time()
        with urllib.request.urlopen(req, timeout=5) as resp:
            t_end = time.time()
            date_header = resp.headers.get("Date")
            if date_header:
                server_ts = parsedate_to_datetime(date_header).timestamp()
                # HTTP Date 精度為 1 秒，以平均值 0.5 秒加上往返一半時間校正
                local_mid = (t_start + t_end) / 2.0
                offset = (server_ts + 0.5) - local_mid
                print(f"[精準校時] 完成！與 Google 伺服器時間差：{offset:+.3f} 秒")
                return offset
    except Exception as e:
        print(f"[校時略過] 無法連線取得時間標頭，使用系統時鐘：{e}")
    return 0.0

def wait_until(target_hour, target_minute, target_second=0, target_us=0, time_offset=0.0, label=""):
    if DRY_RUN:
        return

    now_ts = time.time() + time_offset
    now = datetime.fromtimestamp(now_ts, tz=TW_TZ)
    target = now.replace(hour=target_hour, minute=target_minute, second=target_second, microsecond=target_us)
    wait_seconds = (target - now).total_seconds()

    if wait_seconds <= 0:
        print(f"[{label}] 目前校時時間 {now.strftime('%H:%M:%S.%f')[:-3]} 已達目標時間，立即執行。")
        return

    if wait_seconds > 1800:
        print("[安全中止] 距離目標時間超過 30 分鐘，停止執行以防提早預約。")
        exit(0)

    print(f"[{label}] 目前 {now.strftime('%H:%M:%S')}，等待 {wait_seconds:.3f} 秒至 {target.strftime('%H:%M:%S.%f')[:-3]}...")
    # 最後 0.05 秒改用精準忙等，避免 time.sleep 系統排程誤差
    if wait_seconds > 0.1:
        time.sleep(wait_seconds - 0.05)
    target_ts = target.timestamp()
    while (time.time() + time_offset) < target_ts:
        pass
    final_now = datetime.fromtimestamp(time.time() + time_offset, tz=TW_TZ)
    print(f"[{label}] 時間到！精準時間：{final_now.strftime('%H:%M:%S.%f')[:-3]}")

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

def fast_type_field(page, locator, text):
    """快速模擬鍵盤輸入並按 Tab 觸發驗證（兼顧速度與表單狀態）"""
    locator.click()
    locator.fill("")
    locator.press_sequentially(text, delay=5)
    page.keyboard.press("Tab")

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

def fill_modal_form(page, dialog):
    inputs = dialog.locator("input[type='text'], input[type='email']")
    count = inputs.count()
    if count >= 3:
        fast_type_field(page, inputs.nth(0), USER_LAST_NAME)
        fast_type_field(page, inputs.nth(1), USER_FIRST_NAME)
        fast_type_field(page, inputs.nth(2), USER_EMAIL)
        return True
    elif count == 2:
        fast_type_field(page, inputs.nth(0), f"{USER_LAST_NAME}{USER_FIRST_NAME}")
        fast_type_field(page, inputs.nth(1), USER_EMAIL)
        return True
    else:
        print(f"[異常] 輸入框數量不符預期 ({count} 個)。")
        return False

def submit_and_check(page, dialog, selected_text):
    submit_btn = dialog.locator("button").filter(has_text=re.compile(r"^(預約|Book)$")).last
    submit_btn.click()
    print(f"[已送出] 已在整點點擊「預約」按鈕（時段：{selected_text}），等待結果...")
    page.wait_for_timeout(2500)

    if page.locator("text=無法預訂時段").count() > 0:
        print(f"⚠️ [{selected_text}] 無法預訂（可能已被搶走或被系統擋下）。")
        page.screenshot(path="test_preview.png")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        return False

    page_content = page.content()
    if "已確認" in page_content or "Confirmed" in page_content or "預約成功" in page_content or not dialog.is_visible():
        page.screenshot(path="test_preview.png")
        print(f"🎉 [成功] 已預約時段：{selected_text}")
        return True

    page.screenshot(path="test_preview.png")
    return False

def get_ordered_slot_indices(page, time_buttons):
    total_slots = time_buttons.count()
    all_times = [time_buttons.nth(i).inner_text().strip() for i in range(total_slots)]
    print(f"目前畫面上共有 {total_slots} 個可預約時段：{all_times}")

    target_local_time = convert_tw_time_to_page_time(page, PREFERRED_TIME)
    slot_indices = list(range(total_slots))
    preferred_idx = None
    if target_local_time:
        for i, t in enumerate(all_times):
            if target_local_time in t:
                preferred_idx = i
                print(f"🎯 找到指定時段：{target_local_time}（對應台灣時間 {PREFERRED_TIME}）")
                break
    if preferred_idx is not None:
        slot_indices.remove(preferred_idx)
        slot_indices.insert(0, preferred_idx)
    return slot_indices

def run_booking():
    if is_already_booked_this_week():
        return

    with sync_playwright() as p:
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
        dialog = page.locator('[role="dialog"]')
        time_buttons = page.locator("button").filter(has_text=":")

        # 1. 09:50 開機後先等待至 09:59:00（期間不浪費時間重複載入）
        if not DRY_RUN:
            time_offset = get_google_time_offset()
            wait_until(9, 59, 0, 0, time_offset=time_offset, label="準備階段")
            # 09:59 再校時一次，確保最後 1 分鐘毫秒級精準
            time_offset = get_google_time_offset()
        else:
            time_offset = 0.0
            print("[測試模式] 略過等待，直接測試填表流程。")

        # 2. 09:59:00 進入預約網頁並取得時段
        print("[步驟 1] 09:59 進入預約網頁並提前填寫資料...")
        page.goto(BOOKING_URL, wait_until="domcontentloaded")

        slots_ready = False
        try:
            time_buttons.first.wait_for(state="visible", timeout=8000)
            slots_ready = True
        except Exception:
            print("[提示] 09:59 畫面上尚未顯示可預約時段，改為 10:00:00 準時重整搶位...")

        if slots_ready:
            slot_indices = get_ordered_slot_indices(page, time_buttons)
            first_idx = slot_indices[0]
            first_btn = time_buttons.nth(first_idx)
            selected_text = first_btn.inner_text().replace("\n", " ")

            print(f"[預填表單] 提前點擊首選時段：{selected_text}")
            first_btn.click()
            dialog.wait_for(state="visible", timeout=5000)

            if not fill_modal_form(page, dialog):
                page.screenshot(path="test_preview.png")
                browser.close()
                return

            if DRY_RUN:
                annotate_taiwan_time_on_modal(page)
                page.screenshot(path="test_preview.png")
                print("🧪 [測試完成] 已成功提前填入資料並停留在此畫面，未點擊「預約」按鈕！")
                browser.close()
                return

            # 3. 靜待 10:00:00.000 準時送出！
            wait_until(10, 0, 0, 0, time_offset=time_offset, label="整點送出")
            if submit_and_check(page, dialog, selected_text):
                mark_as_booked()
                browser.close()
                return

            # 若首選時段失敗，改搶其餘時段
            for idx in slot_indices[1:]:
                btn = time_buttons.nth(idx)
                text = btn.inner_text().replace("\n", " ")
                print(f"[備援搶位] 改試時段：{text}")
                btn.click()
                dialog.wait_for(state="visible", timeout=5000)
                if fill_modal_form(page, dialog) and submit_and_check(page, dialog, text):
                    mark_as_booked()
                    browser.close()
                    return
        else:
            # 備案：若 09:59 真的尚未開放時段，則 10:00:00.000 立刻重整並快速填表送出
            wait_until(10, 0, 0, 0, time_offset=time_offset, label="整點重整")
            page.reload(wait_until="domcontentloaded")
            try:
                time_buttons.first.wait_for(state="visible", timeout=10000)
            except Exception:
                print("[失敗] 10:00 後畫面上仍沒有任何可預約的時段。")
                page.screenshot(path="test_preview.png")
                browser.close()
                return

            slot_indices = get_ordered_slot_indices(page, time_buttons)
            for idx in slot_indices:
                btn = time_buttons.nth(idx)
                text = btn.inner_text().replace("\n", " ")
                btn.click()
                dialog.wait_for(state="visible", timeout=5000)
                if fill_modal_form(page, dialog) and submit_and_check(page, dialog, text):
                    mark_as_booked()
                    browser.close()
                    return

        print("[結束] 所有可用時段皆嘗試失敗，請查看 test_preview.png。")
        browser.close()

if __name__ == "__main__":
    run_booking()
