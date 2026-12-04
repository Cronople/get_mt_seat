import time
import logging
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoAlertPresentException

from .. import notify

log = logging.getLogger("core")

# 기존 printL 레벨(1~4) → logging 레벨. 출력 여부는 logging 설정(-l 옵션)이 정한다.
_LEVELS = {1: logging.DEBUG, 2: logging.INFO, 3: logging.WARNING, 4: logging.ERROR}


def printL(arg, text, log_level=1):
    # arg(설정 레벨)는 호환용으로만 받는다. 필터링은 app.logging_setup 이 담당.
    log.log(_LEVELS.get(log_level, logging.INFO), text)


def wait_element(driver, t, element, clickable=False):
    target = WebDriverWait(driver, t).until(EC.visibility_of_element_located(element))
    if clickable:
        target.click()
    return target


def send_message(presetData, txt, repeat=1):
    # 기존: 토큰을 URL에 붙인 GET 요청. → app.notify 의 Notifier(텔레그램·Slack·Discord)로 전달
    n = notify.get_current()
    if n is None:
        log.info('[알림 채널 없음] %s', txt)
        return
    for _ in range(0, repeat):
        n.send(txt)


def checkAlert(driver, delay_t=.4):
    try:
        WebDriverWait(driver, 10).until(EC.alert_is_present())  # 알림 창이 나타날 때까지 대기
        alert = driver.switch_to.alert
        alertText = alert.text
        log.info('alert: %s', alertText)

        alert.accept()
        time.sleep(delay_t)
        if ("확인해주세요" in alertText):
            # 단일 등급이 아닌 곳에서 뜨는 알림. 선택하신 좌석등급과 가격이 맞는지 확인해주세요.
            return False
        else:
            return True
    except (TimeoutException, NoAlertPresentException):
        return False
