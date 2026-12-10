"""카카오 로그인 중간 화면 버튼 (2026-12-07 실제 화면 기준): '로그인 확인'의 [확인], '멜론에 로그인합니다'의 [계속하기]."""
import types

from app.core import ticketPage


class Btn:
    def __init__(self, text, shown=True):
        self.text, self.shown, self.clicked = text, shown, 0

    def is_displayed(self):
        return self.shown

    def click(self):
        self.clicked += 1


class Drv:
    def __init__(self, url, title, buttons):
        self.current_url, self.title, self.buttons = url, title, buttons

    def find_elements(self, by, sel):
        return self.buttons.get(sel, [])


CONFIRM_URL = "https://accounts.kakao.com/login/?continue=https%3A%2F%2Fkauth.kakao.com%2Foauth%2Fauthorize"


def test_login_confirm_page_presses_ok_only_after_user_confirms():
    """[확인]은 사용자가 런처에서 '카카오 인증 완료'를 보냈을 때만, 그리고 버튼이 보일 때만 누른다."""
    ok = Btn("확인", shown=False)
    d = Drv(CONFIRM_URL, "카카오계정 로그인 확인", {"button.btn_g": [ok, Btn("QR코드 로그인")]})
    assert ticketPage.kakao_page(d) == "confirm"
    assert not ticketPage._kakao_confirm(d, confirmed=True)   # 처음 15초는 로딩 표시만 (버튼 숨김)
    ok.shown = True
    assert not ticketPage._kakao_confirm(d)                   # 인증 완료 신호 없으면 누르지 않음
    assert ok.clicked == 0
    assert ticketPage._kakao_confirm(d, confirmed=True) and ok.clicked == 1


def test_consent_page_presses_continue():
    cont, other = Btn("계속하기"), Btn("다른 카카오계정으로 로그인")
    d = Drv("https://kauth.kakao.com/oauth/authorize?client_id=x", "카카오계정으로 로그인",
            {"button.btn_confirm": [cont], "button.btn_g": [other, cont]})
    assert ticketPage._kakao_confirm(d)
    assert cont.clicked == 1 and other.clicked == 0


def test_id_password_page_is_left_alone():
    sub = Btn("로그인")
    d = Drv("https://accounts.kakao.com/login/?continue=x", "카카오계정", {"button.btn_g": [sub]})
    assert not ticketPage._kakao_confirm(d) and sub.clicked == 0


def test_security_quiz_is_detected_and_never_clicked():
    """[로그인] 직후 나오는 보안 확인(그림 문제)은 사용자 몫: 화면 종류만 알아보고 아무것도 누르지 않는다."""
    close = Btn("닫기")

    class Q(Drv):
        def find_elements(self, by, sel):
            if sel == ticketPage.QUIZ_XPATH:
                return [Btn("안전한 서비스 이용을 위해 아래 문제에 답해 주세요.")]
            return super().find_elements(by, sel)
    d = Q("https://accounts.kakao.com/login/?continue=x", "카카오계정", {"button.btn_g": [close]})
    assert ticketPage.kakao_page(d) == "quiz"
    assert not ticketPage._kakao_confirm(d, confirmed=True) and close.clicked == 0


def test_confirm_signal_is_kept_until_ok_button_appears(monkeypatch):
    """런처 [카카오 인증 완료]를 [확인] 버튼이 나오기 전에 눌러도 신호를 잃지 않고, 버튼이 나오면 누른다."""
    ok = Btn("확인", shown=False)
    d = Drv(CONFIRM_URL, "카카오계정 로그인 확인", {"button.btn_g": [ok]})
    d.window_handles = ["main"]
    sent = iter([True] + [False] * 1000)          # 신호는 처음 한 번만 옴
    ticks = {"n": 0}

    def sleep(_):
        ticks["n"] += 1
        if ticks["n"] == 3:
            ok.shown = True                         # 버튼이 늦게 나타남
        if ok.clicked:
            d.current_url = "https://ticket.melon.com/performance/index.htm?prodId=1"
    monkeypatch.setattr(ticketPage.time, "sleep", sleep)
    monkeypatch.setattr(ticketPage, "send_message", lambda *a, **k: None)
    assert ticketPage._back_to_ticket(d, {}, timeout=5, confirm=lambda: next(sent))
    assert ok.clicked == 1
