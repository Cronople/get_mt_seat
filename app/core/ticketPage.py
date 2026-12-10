import time
from selenium.webdriver.common.by import By
import logging
from selenium.common.exceptions import NoSuchElementException, TimeoutException, WebDriverException
from .essentialDef import send_message, wait_element, printL

log = logging.getLogger('core.ticketPage')


# 로그인 화면 선택자 — 2026-12-04 실제 페이지 확인: 로그인 방식 선택 화면(accounts.melon.com)이 새로 생겼고
# 카카오 로그인은 새 창이 아니라 같은 탭으로 열린다. 멜론 비밀번호 칸 id는 pwd → pw. (v1 선택자는 대체로 남겨 둠)
KAKAO_ENTRY = [(By.CSS_SELECTOR, "button.intro__btn-kakao"), (By.XPATH, '//*[@id="conts_section"]/div/div/div[1]/button')]
MELON_ENTRY = [(By.CSS_SELECTOR, "button.intro__btn-melon"), (By.XPATH, '//*[@id="conts_section"]/div/div/div[2]/button')]
KAKAO_SUBMIT = [(By.CSS_SELECTOR, "button.btn_g.highlight.submit"), (By.CSS_SELECTOR, "button[type=submit].submit"),
                (By.XPATH, '//*[@id="mainContent"]/div/div/form/div[4]/button[1]')]
# 상단 로그인 버튼: 공연 페이지는 #global_top_ticketLogin_Button, 메인 페이지는 a.btn_g_login(javascript:loginStrat()) — 2026-12-07 확인
LOGIN_BTN = [(By.ID, "global_top_ticketLogin_Button"), (By.CSS_SELECTOR, "a.btn_g_login"), (By.CSS_SELECTOR, "a[href*='loginStrat']")]
LOGIN_WAIT_SEC = 300   # 카카오 2차 인증 등 사용자가 휴대폰에서 승인하고 런처에서 '인증 완료'를 보낼 시간


def _first(driver, locators, timeout=10):
    """여러 후보 선택자 중 먼저 보이는 요소."""
    end = time.monotonic() + timeout
    while True:
        for by, value in locators:
            for el in driver.find_elements(by, value):
                if el.is_displayed():
                    return el
        if time.monotonic() > end:
            raise TimeoutException(f"요소 없음: {locators[0][1]}")
        time.sleep(0.3)


# 짧은 시간에 로그인을 여러 번 하면 [로그인] 직후 나오는 보안 확인(지도 그림 문제) — 2026-12-07 실제 확인. 사용자가 직접 푼다.
QUIZ_XPATH = "//*[contains(text(), '아래 문제에 답해 주세요')]"


def kakao_page(driver) -> str | None:
    """카카오 로그인 중간 화면 종류: 'confirm'(로그인 확인 — 휴대폰 승인 대기) / 'consent'(멜론에 로그인합니다) / None.
    순서 (2026-12-07 실제 확인): 아이디·비밀번호 → '카카오계정 로그인 확인'(accounts.kakao.com, "카카오톡으로 로그인 확인 메세지가
    전송되었습니다", 처음엔 로딩 표시 → 약 15초 뒤 button.btn_g [확인]) → '해당 카카오계정으로 멜론에 로그인합니다'
    (kauth.kakao.com/oauth/authorize, [계속하기] button.btn_confirm) → 멜론."""
    url = driver.current_url
    if "kauth.kakao.com/oauth/authorize" in url:
        return "consent"
    if "accounts.kakao.com" in url and "로그인 확인" in (driver.title or ""):
        return "confirm"
    if "accounts.kakao.com" in url and any(e.is_displayed() for e in driver.find_elements(By.XPATH, QUIZ_XPATH)):
        return "quiz"
    return None


def _visible_button(driver, css, text):
    for b in driver.find_elements(By.CSS_SELECTOR, css):
        if b.is_displayed() and text in b.text.strip():
            return b
    return None


def _kakao_confirm(driver, confirmed=False) -> bool:
    """카카오 중간 화면의 버튼을 누른다. 누르면 True.
    - [계속하기](멜론에 로그인합니다): 항상 누른다.
    - [확인](로그인 확인): 사용자가 '인증 완료'를 보냈을 때만(confirmed). 휴대폰 승인을 바로 하면 화면이 저절로 넘어가지만,
      약 30초 넘게 늦게 하면 저절로 넘어가지 않아 [확인]을 눌러야 한다. PC 쪽에서는 승인 시점을 알 수 없으므로 사용자가 런처
      실행 화면의 [카카오 인증 완료]로 알려 준다 (2026-12-07 사용자 설명·결정)."""
    kind = kakao_page(driver)
    if kind == "consent":
        b = _visible_button(driver, "button.btn_confirm", "계속")
        if b:
            b.click()
            log.info("카카오 '멜론에 로그인합니다' 화면 - [계속하기] 누름")
            return True
    elif kind == "confirm" and confirmed:
        b = _visible_button(driver, "button.btn_g", "확인")
        if b:
            b.click()
            log.info("카카오 로그인 확인 화면 - 사용자 '인증 완료'에 따라 [확인] 누름")
            return True
    return False


def _type(el, text: str) -> None:
    """바로 입력. (5초 뒤·한 글자씩 입력도 해 봤으나 보안 확인 문제가 줄지 않아 원래대로 — 2026-12-07 사용자 결정.
    보안 확인 문제가 나오면 런처·알림으로 알리고 사용자가 푼다.)"""
    el.clear()
    el.send_keys(text)


def _kakao_save_signed_in(driver) -> None:
    """'간편로그인 정보 저장'을 체크 — 다음부터 아이디·비밀번호를 다시 넣지 않게 (2026-12-07 사용자 요청).
    실제 화면: input#saveSignedIn--4[name=saveSignedIn] (숨김) + label#label-saveSignedIn."""
    boxes = driver.find_elements(By.CSS_SELECTOR, "input[name='saveSignedIn']")
    if not boxes:
        log.info("간편로그인 정보 저장 체크박스 없음")
        return
    if boxes[0].is_selected():
        return
    labels = [e for e in driver.find_elements(By.CSS_SELECTOR, "#label-saveSignedIn, label[for='saveSignedIn--4']") if e.is_displayed()]
    (labels[0] if labels else boxes[0]).click()
    log.info("간편로그인 정보 저장 체크 %s", "됨" if boxes[0].is_selected() else "안 됨(화면 확인 필요)")


def _kakao_fill(driver, _id: str, _pw: str) -> None:
    """카카오 아이디·비밀번호 입력 → 간편로그인 저장 체크 → [로그인]."""
    id_box = _first(driver, [(By.ID, 'loginId--1')], 10)
    if (id_box.get_attribute("value") or "") != _id:
        _type(id_box, _id)
    _type(driver.find_element(By.ID, 'password--2'), _pw)
    _kakao_save_signed_in(driver)
    _first(driver, KAKAO_SUBMIT, 5).click()


def _back_to_ticket(driver, presetData, timeout=LOGIN_WAIT_SEC, confirm=None):
    """로그인 뒤 티켓 사이트로 돌아올 때까지 기다린다 (2차 인증 중이면 30초마다 알림).
    confirm: 사용자가 '카카오 인증 완료'를 보냈는지 묻는 함수 (한 번 True를 돌려주면 소비됨). 없으면 [확인]은 누르지 않는다."""
    end = time.monotonic() + timeout
    last_notice = time.monotonic()
    told_confirm = told_quiz = pending = False
    quiz_gone_at = None
    while time.monotonic() < end:
        handles = driver.window_handles
        if len(handles) > 1:  # v1처럼 새 창 로그인이면 창이 닫힐 때까지
            pass
        elif "ticket.melon.com" in driver.current_url:
            if told_confirm or told_quiz:
                log.info("[단계 1/8] 접속·로그인")
            return True
        else:
            kind = kakao_page(driver)
            if kind == "quiz" and not told_quiz:
                told_quiz, quiz_gone_at = True, None
                log.warning("카카오 보안 확인 문제 표시 - 사용자가 직접 풀어야 함")
                log.info("[단계 1/8] 카카오 보안 확인")
                send_message(presetData, '카카오 보안 확인 문제가 나왔습니다 - 크롬 창에서 직접 풀어 주세요 (풀면 자동으로 이어갑니다)')
            elif kind != "quiz" and told_quiz and quiz_gone_at is None:
                # 문제를 풀었다 → 이어서 자동 진행. 카카오가 스스로 로그인을 이어 가지 않고 입력 화면에 머물면 [로그인]을 다시 누른다
                quiz_gone_at = time.monotonic()
                log.info("카카오 보안 확인 문제가 사라짐 - 자동 진행")
                log.info("[단계 1/8] 접속·로그인")
            if (told_quiz and quiz_gone_at and kind is None and time.monotonic() - quiz_gone_at >= 3
                    and "accounts.kakao.com" in driver.current_url
                    and any(e.is_displayed() for e in driver.find_elements(By.ID, 'loginId--1'))):
                told_quiz, quiz_gone_at = False, None   # 다시 나오면 다시 알린다
                log.info("보안 확인 뒤 로그인 화면에 머묾 - 다시 입력하고 [로그인]")
                _kakao_fill(driver, presetData.get('id', ''), presetData.get('pw', ''))
            if kind == "confirm" and not told_confirm:
                told_confirm = True
                log.info("카카오 로그인 확인 화면 - 휴대폰 승인 대기")
                log.info("[단계 1/8] 카카오 인증")   # 런처 실행 화면에 [카카오 인증 완료] 버튼이 나타난다 (app/procs.py STAGE_RE)
                send_message(presetData, '카카오톡에서 로그인 확인을 승인하세요. 승인 후에도 화면이 넘어가지 않으면 '
                                         '런처 실행 화면의 [카카오 인증 완료]를 누르세요')
            # '인증 완료' 신호는 [확인]을 실제로 누를 때까지 들고 있는다 (버튼이 아직 안 보일 때 받은 신호를 잃지 않게 —
            # 2026-12-07 런처 e2e에서 발견: 확인 화면이 뜨자마자 누르면 버튼이 나오기 전이라 신호가 사라졌다)
            if confirm and confirm():
                pending = True
            if _kakao_confirm(driver, confirmed=pending) and kind == "confirm":
                pending = False
        if time.monotonic() - last_notice >= 30:
            send_message(presetData, '로그인 인증 대기 중 - 휴대폰에서 카카오 인증을 확인하세요')
            last_notice = time.monotonic()
        time.sleep(1)
    return False


def login(driver, presetData, confirm=None):
    _platform = presetData['loginMethod']
    _id = presetData['id']
    _pw = presetData['pw']
    try:
        btns = [b for by, v in LOGIN_BTN for b in driver.find_elements(by, v) if b.is_displayed()]
        if not btns:
            log.info('이미 로그인되어 있음 (상단에 로그인 버튼 없음)')
            return
        btns[0].click()
        if _platform in '카카오':
            log.info('카카오 로그인')
            _first(driver, KAKAO_ENTRY).click()
            time.sleep(2)
            if len(driver.window_handles) > 1:  # v1: 새 창
                driver.switch_to.window(driver.window_handles[-1])
            if driver.find_elements(By.ID, 'loginId--1'):
                _kakao_fill(driver, _id, _pw)   # 바로 입력, 간편로그인 저장 체크
            else:
                log.info('카카오에 저장된 로그인으로 진행')
        else:
            log.info('멜론 로그인')
            _first(driver, MELON_ENTRY).click()
            id_box = _first(driver, [(By.ID, 'id')], 10)
            id_box.clear()
            id_box.send_keys(_id)
            _first(driver, [(By.ID, 'pw'), (By.ID, 'pwd')], 5).send_keys(_pw)
            driver.find_element(By.ID, 'btnLogin').click()
        if _back_to_ticket(driver, presetData, confirm=confirm):
            log.info('로그인 완료')
        else:
            send_message(presetData, '로그인이 끝나지 않았습니다 - 브라우저에서 직접 로그인해 주세요')
            log.warning('로그인 대기 시간 초과 (현재 주소: %s)', driver.current_url)
        driver.switch_to.window(driver.window_handles[0])
    except WebDriverException as e:
        # 기존 동작 유지: 로그인 실패해도 계속 진행 (사용자가 직접 로그인할 수 있음). 원인은 로그에 남긴다.
        send_message(presetData, '로그인 오류 발생 - 브라우저에서 직접 로그인해 주세요')
        log.error("로그인 오류 발생: %s", e.__class__.__name__, exc_info=True)


def checkDateSector(driver):
    try:
        driver.find_element(by=By.ID, value='ticketReservation_Btn')
        return False
    except NoSuchElementException:
        return True


def checkTimeSector(driver, seletedTime):
    # box_type_list가 나타날 때까지 기다림
    try:
        list_box = wait_element(driver, 1, (By.CSS_SELECTOR, "#section_time .box_type_list"))
        
        if seletedTime == 0:
            return 0
        else:
            # 시간 목록을 포함하는 ul 요소를 찾음
            time_list_ul = list_box.find_element(By.ID, "list_time")
            
            # 모든 li.item_time 요소를 찾음
            time_items = time_list_ul.find_elements(By.CSS_SELECTOR, "li.item_time")
            
            timeList = []
            for item in time_items:
                # 각 항목의 텍스트에서 시간 정보를 추출 (trim을 위해 strip() 사용)
                button_element = item.find_element(By.TAG_NAME, "button")
                timeList.append(button_element)
            
            return timeList
    except (TimeoutException, NoSuchElementException):
        log.debug('회차 목록 없음', exc_info=True)
        return None


def selectDate(driver, seleted_date):
    # ID - box_list_date : 날짜 선택 리스트, item_date: 날짜
    wait_element(driver, 5, (By.ID, 'box_list_date'))
    date_list = driver.find_element(by=By.ID, value='box_list_date')
    dates = date_list.find_elements(by=By.CLASS_NAME, value='item_date')

    if len(dates) > 1:
        if seleted_date == '':
            for i, e in enumerate(dates):
                print(i,'] ', e.text, flush=True)
            print('---------------------------')
            date = input('날짜 선택 (숫자로): ')
            seleted_date = date
        else:
            date = seleted_date
        dates[int(date)].click()
    else:
        dates[0].click()
