# -*- coding: utf-8 -*-
"""주식선물 이론가 — 보유비용 모형, 배당 없음. 선물 이론가 계산은 여기 한 곳.
  이론가 = 기초자산가 × carry(금리, 남은 날),  carry = 1 + 금리 × 남은 날 ÷ DAYS
금리는 시세 창구 interest_rates 의 RATE — 거래소가 주식선물 이론가에 쓰는 CD 91일물."""

RATE = "C D (91일)"   # interest_rates 원천 이름
DAYS = 365   # 남은 날 셈: 달력 날 ÷ 365


def carry(rate, days):
    """금리(연 %)로 days 일 굴린 배수"""
    return 1 + rate / 100 * days / DAYS


def theo(spot, rate, days):
    """만기까지 days 일 남은 선물 이론가(배당 없음)"""
    return spot * carry(rate, days)


def spread_theo(spot, rate, days_near, days_far):
    """스프레드 이론가 = 차월물 이론가 − 근월물 이론가(각각 배당 없이)"""
    return theo(spot, rate, days_far) - theo(spot, rate, days_near)
