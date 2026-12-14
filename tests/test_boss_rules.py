# -*- coding: utf-8 -*-

import unittest

from boss_rules import (
    DAILY_MIN,
    MONTHLY_MIN,
    build_prompt,
    detect_direction,
    judge_locally,
    parse_salary,
    parse_verdict,
)


class SalaryTests(unittest.TestCase):
    def test_monthly_k_range_uses_lower_bound(self):
        info = parse_salary("4-8K")
        self.assertTrue(info.ok)
        self.assertEqual(info.kind, "monthly")
        self.assertEqual(info.low, 4000)
        self.assertEqual(info.high, 8000)

    def test_en_dash_range_from_boss_card(self):
        info = parse_salary("4–8K")
        self.assertTrue(info.ok)
        self.assertEqual(info.low, 4000)

    def test_monthly_below_threshold_is_rejected(self):
        info = parse_salary("3-6K")
        self.assertFalse(info.ok)
        self.assertEqual(info.low, 3000)
        self.assertIn(str(MONTHLY_MIN), info.reason)

    def test_daily_range_is_rejected_and_does_not_become_monthly(self):
        info = parse_salary("150-250 元/天")
        self.assertFalse(info.ok)
        self.assertEqual(info.kind, "daily")
        self.assertEqual(info.low, 150)
        self.assertIn(str(DAILY_MIN), info.reason)

    def test_daily_threshold_passes_at_equality(self):
        info = parse_salary("200-300元/天")
        self.assertTrue(info.ok)
        self.assertEqual(info.low, 200)

    def test_negotiable_has_explicit_reason(self):
        info = parse_salary("薪资面议")
        self.assertFalse(info.ok)
        self.assertIn("面议", info.reason)
        self.assertIn("无法确认薪资下限", info.reason)

    def test_upper_only_has_explicit_reason(self):
        info = parse_salary("最高 8K")
        self.assertFalse(info.ok)
        self.assertIn("上限", info.reason)

    def test_postfix_upper_only_is_not_treated_as_lower_bound(self):
        info = parse_salary("8K以下")
        self.assertFalse(info.ok)
        self.assertIn("上限", info.reason)

    def test_incomplete_or_upper_only(self):
        for salary in ("-8K", "\ue099-15K", "□-6K", "至高8K", "250元/天以下", "-K·薪"):
            self.assertFalse(parse_salary(salary).ok, salary)

    def test_yuan_month_and_annual_units(self):
        self.assertEqual(parse_salary("4000-8000元/月").low, 4000)
        self.assertTrue(parse_salary("20-30万/年").ok)


class DirectionTests(unittest.TestCase):
    def test_embedded_title(self):
        ok, reason, keyword = detect_direction("嵌入式软件工程师", "负责产品开发")
        self.assertTrue(ok)
        self.assertEqual(keyword, "嵌入式")
        self.assertIn("标题", reason)

    def test_stm32_in_description(self):
        ok, reason, keyword = detect_direction("硬件工程师", "负责 STM32 固件与板级驱动开发")
        self.assertTrue(ok)
        self.assertIn("职责", reason)

    def test_non_embedded_is_rejected(self):
        ok, _, _ = detect_direction("Java 后端工程师", "负责服务端接口")
        self.assertFalse(ok)

    def test_software_hardware_and_mixed_language(self):
        for title, desc in [
            ("PCB嵌入式开发工程师", ""), ("嵌入式硬件测试工程师", ""),
            ("硬件工程师", "负责基于STM32F407的原理图设计"),
            ("电子工程师", "负责MCU选型及PCB布线"), ("Embedded硬件FAE", ""),
            ("硬件工程师", "控制板设计及软硬件联调"), ("固件测试", ""),
            ("驱动工程师", "负责BSP开发"), ("硬件工程师", "ESP32硬件调试"),
        ]:
            with self.subTest(title=title, desc=desc):
                self.assertTrue(judge_locally(title, "4K", desc)["match"])
        self.assertFalse(judge_locally("硬件工程师", "6K", "电脑装机")["match"])

    def test_embedded_sales_is_rejected(self):
        ok, reason, _ = detect_direction("嵌入式产品销售", "负责客户拓展")
        self.assertFalse(ok)
        self.assertIn("销售", reason)


class JudgeTests(unittest.TestCase):
    def test_acceptance_case_one(self):
        verdict = judge_locally("嵌入式软件工程师", "4-8K", "硕士，3 年经验")
        self.assertTrue(verdict["match"], verdict)
        self.assertIn("4000", verdict["reason"])

    def test_acceptance_case_two(self):
        verdict = judge_locally("嵌入式实习生", "150-250 元/天", "负责嵌入式开发")
        self.assertFalse(verdict["match"])
        self.assertIn("150", verdict["reason"])

    def test_acceptance_case_four(self):
        verdict = judge_locally("嵌入式开发", "薪资面议", "负责嵌入式软件开发")
        self.assertFalse(verdict["match"])
        self.assertIn("面议", verdict["reason"])

    def test_empty_description_still_works_when_title_and_salary_known(self):
        verdict = judge_locally("嵌入式软件开发", "6-9K", "")
        self.assertTrue(verdict["match"], verdict)

    def test_prompt_renders_builtin_vars(self):
        text = build_prompt("标题={jobTitle}\n详情={jobDescription}", "嵌入式", "STM32")
        self.assertIn("标题=嵌入式", text)
        self.assertIn("详情=STM32", text)

    def test_verdict_parser_accepts_code_fence(self):
        ok, reason = parse_verdict('```json\n{"match": true, "reason": "嵌入式 6K"}\n```')
        self.assertTrue(ok)
        self.assertEqual(reason, "嵌入式 6K")

    def test_verdict_parser_fails_closed(self):
        ok, reason = parse_verdict("看起来可以")
        self.assertFalse(ok)
        self.assertIn("JSON", reason)


if __name__ == "__main__":
    unittest.main()
