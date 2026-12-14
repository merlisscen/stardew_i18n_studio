import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import stardew_i18n_tool as mod


class TestStardewI18nStudio(unittest.TestCase):
    def test_jsonc_comments_and_empty_values(self):
        sample = r'''
        {
          // comment outside
          "url.link": "Visit https://stardew.wiki // great site /* not a comment */",
          /* multi-line
             "fake.key": "must not appear",
          */
          "empty.val": "",
          "escaped.quotes": "She said \"hello\"!\nNext line.",
          "trailing": "ok",
        }
        '''
        pr = mod.parse_i18n_text(sample)
        self.assertEqual(pr.mode, "json")
        self.assertEqual(pr.data["url.link"], "Visit https://stardew.wiki // great site /* not a comment */")
        self.assertNotIn("fake.key", pr.data)
        self.assertEqual(pr.data["empty.val"], "")
        self.assertEqual(pr.data["escaped.quotes"], 'She said "hello"!\nNext line.')
        self.assertEqual(pr.data["trailing"], "ok")

    def test_bulldozer_v2_fallback(self):
        broken = '''
        // comment
        "k1": "value // still inside"
        "k2": ""
        "k1": "updated"
        '''
        pr = mod.parse_i18n_text(broken)
        self.assertEqual(pr.mode, "bulldozer")
        self.assertEqual(pr.data, {"k1": "updated", "k2": ""})
        self.assertEqual(pr.duplicates, ["k1"])

    def test_money_not_flagged_as_portrait_token(self):
        issues = mod.check_stardew_tokens("shop.price", "It costs $500 or $1000!$h", "Это стоит 500з или 1000з!$h")
        self.assertEqual(issues, [])

        issues_bad = mod.check_stardew_tokens("shop.price", "It costs $500!$h$b", "Это стоит 500з!$h")
        self.assertEqual(len(issues_bad), 1)
        self.assertIn("$b", issues_bad[0].message)

    def test_pure_token_not_flagged_as_untranslated(self):
        old_tr = json.dumps({"pure.tok": "{{PlayerName}}", "real.en": "Hello world"})
        new_orig = json.dumps({"pure.tok": "{{PlayerName}}", "real.en": "Hello world"})
        res = mod.analyze_i18n(old_tr, new_orig)
        self.assertNotIn("pure.tok", res.untranslated)
        self.assertIn("real.en", res.untranslated)

    def test_3way_merge_patch_and_qa(self):
        old_orig = json.dumps({
            "greet": "Hello {{PlayerName}}!$h#$b#Nice day!",
            "quest": "Bring {0} apples^To Lewis",
            "old_only": "Legacy text",
        })
        old_tr = json.dumps({
            "greet": "Привет {{ИмяИгрока}}!$h#Хороший день!",
            "quest": "Принеси {0} яблок^Льюису",
            "old_only": "Старый текст",
        })
        new_orig = json.dumps({
            "greet": "Hello {{PlayerName}}!$h#$b#Nice day!",
            "quest": "Bring {0} golden apples^To Lewis",
            "brand_new": "Welcome to Pelican Town! %noun",
        })
        patch_tr = json.dumps({"brand_new": "Добро пожаловать в Пеликан! %noun"})

        res = mod.analyze_i18n(old_tr, new_orig, old_orig, patch_tr, keep_removed_in_merge=False)
        self.assertEqual(list(res.new_keys.keys()), ["brand_new"])
        self.assertEqual(list(res.removed_keys.keys()), ["old_only"])
        self.assertIn("quest", res.changed_orig)
        self.assertEqual(list(res.merged.keys()), ["greet", "quest", "brand_new"])
        self.assertEqual(res.merged["brand_new"], "Добро пожаловать в Пеликан! %noun")

        greet_issues = [i for i in res.qa_issues if i.key == "greet"]
        self.assertGreaterEqual(len(greet_issues), 3)
        self.assertEqual([i for i in res.qa_issues if i.key in ("quest", "brand_new")], [])

    def test_smart_encodings(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_cp = os.path.join(tmp, "cp1251.json")
            with open(p_cp, "wb") as f:
                f.write('{"a": "Привет"}'.encode("cp1251"))
            txt, enc = mod.read_text_smart(p_cp)
            self.assertEqual(enc, "cp1251")
            self.assertIn("Привет", txt)

            p_u16 = os.path.join(tmp, "u16.json")
            with open(p_u16, "wb") as f:
                f.write('{"a": "Привет"}'.encode("utf-16"))
            txt16, enc16 = mod.read_text_smart(p_u16)
            self.assertEqual(enc16, "utf-16")
            self.assertEqual(mod.parse_i18n_text(txt16).data, {"a": "Привет"})

    def test_empty_json_file_shows_russian_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_empty = os.path.join(tmp, "default.json")
            with open(p_empty, "wb"):
                pass

            with self.assertRaises(mod.EmptyFileError) as ctx:
                mod.read_text_smart(p_empty)

            message = str(ctx.exception)
            self.assertIn("default.json", message)
            self.assertIn("пуст (0 байт)", message)
            self.assertIn("JSON-файл SMAPI", message)

    def test_sve_25k_performance(self):
        big_old = json.dumps(
            {f"sve.npc.{i}": f"Перевод {i} {{{{Player}}}}$h" for i in range(25000)}, ensure_ascii=False
        )
        big_new = json.dumps(
            {f"sve.npc.{i}": f"Original {i} {{{{Player}}}}$h" for i in range(500, 25500)}, ensure_ascii=False
        )
        t0 = time.perf_counter()
        res = mod.analyze_i18n(big_old, big_new)
        dt = time.perf_counter() - t0
        self.assertEqual(len(res.new_keys), 500)
        self.assertEqual(len(res.removed_keys), 500)
        self.assertEqual(len(res.qa_issues), 0)
        self.assertLess(dt, 3.0)


    def test_gender_switches_16_tags_and_mail_items(self):
        # Russian translator intentionally adds ${...^...}$ where English had no gender: must NOT warn
        self.assertEqual(
            mod.check_stardew_tokens(
                "dlg.gender",
                "You are awesome!",
                "Ты просто ${крутой^крутая}$!",
            ),
            [],
        )
        # Broken ${ without closing }$ MUST be an error
        broken_gender = mod.check_stardew_tokens(
            "dlg.broken_gender",
            "Hello!",
            "Привет, ${парень^девушка}!",
        )
        self.assertTrue(any(i.kind == "error" for i in broken_gender))

        # Regular translated UI brackets [Нажмите E] must NOT trigger false positives
        self.assertEqual(
            mod.check_stardew_tokens("ui.hint", "[Press E] to open", "[Нажмите E], чтобы открыть"),
            [],
        )
        # Broken mail tag [letterbg ...] or % item ... %% or #% MUST trigger errors
        bad_mail = mod.check_stardew_tokens(
            "mail.gift",
            "Take this! % item object 388 50 %%[letterbg 2][#]Gift",
            "Возьми это![#]Подарок",
        )
        msgs = " | ".join(i.message for i in bad_mail)
        self.assertIn("% item", msgs)
        self.assertIn("letterbg 2", msgs)

        # Missing ^ when original had ^ is a warning, not an error
        lost_caret = mod.check_stardew_tokens("dlg.boy_girl", "Good boy^Good girl", "Молодец")
        self.assertEqual(len(lost_caret), 1)
        self.assertEqual(lost_caret[0].kind, "warn")

        # Nested {{i18n: ... |arg={{Val}}}} works cleanly
        self.assertEqual(
            mod.check_stardew_tokens(
                "nested",
                "Today: {{i18n: today |day={{DayOfWeek}}}}",
                "Сегодня: {{i18n: today |day={{DayOfWeek}}}}",
            ),
            [],
        )

    def test_prompt_builders_for_new_and_qa(self):
        bundle = mod.build_translate_prompt_bundle({"k1": "Hello @!$h"})
        self.assertIn('"k1": "Hello @!$h"', bundle)
        self.assertIn("{{...}}", bundle)

        res = mod.analyze_i18n(
            json.dumps({"k1": "Привет {{Игрок}}!"}),
            json.dumps({"k1": "Hello {{Player}}!", "k2": "New line"}),
        )
        qa_bundle = mod.build_qa_audit_prompt_bundle(res)
        self.assertIn('"k1"', qa_bundle)
        self.assertIn("Hello {{Player}}!", qa_bundle)
        self.assertIn("ЦЕЛЕНАПРАВЛЕННО", qa_bundle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
