"""Flask 路由端到端测试 + 设计表单解析测试。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.forms import parse_design_form
from app.seed import seed_design


class FormStub(dict):
    def get(self, key, default=None):
        return self[key] if key in self else default


def form_data_from_design(d):
    """把一份 design（含 uid）展开为设计页表单数据。"""
    data = FormStub()
    data["weight_a_mass"] = str(d["weights"][0]["mass"])
    data["weight_a_count"] = str(d["weights"][0]["count"])
    data["weight_b_mass"] = str(d["weights"][1]["mass"])
    data["weight_b_count"] = str(d["weights"][1]["count"])
    order = []
    for i, rod in enumerate(d["rods"]):
        p = f"rod-{i}"
        order.append(str(i))
        data[f"{p}-id"] = rod["id"]
        if rod.get("uid"):
            data[f"{p}-uid"] = rod["uid"]
        data[f"{p}-weight"] = str(rod["weight"])
        data[f"{p}-orn_count"] = str(len(rod["ornaments"]))
        for j, o in enumerate(rod["ornaments"]):
            data[f"{p}-orn-{j}-pos"] = str(o["pos"])
            data[f"{p}-orn-{j}-weight"] = str(o["weight"])
        data[f"{p}-hole_count"] = str(len(rod["holes"]))
        for j, h in enumerate(rod["holes"]):
            data[f"{p}-hole-{j}-pos"] = str(h["pos"])
        data[f"{p}-hanger_count"] = str(len(rod["hangers"]))
        for j, h in enumerate(rod["hangers"]):
            data[f"{p}-hanger-{j}-pos"] = str(h["pos"])
            data[f"{p}-hanger-{j}-child_id"] = h["child_id"]
    data["rod_order"] = ",".join(order)
    return data


def seed_form_data():
    return form_data_from_design(seed_design())


class FormParseTests(unittest.TestCase):
    def test_parse_seed_form_roundtrip(self):
        design, errors = parse_design_form(seed_form_data())
        self.assertEqual(errors, [])
        self.assertEqual(len(design["rods"]), 3)
        ids = [r["id"] for r in design["rods"]]
        self.assertEqual(ids, ["T", "L", "R"])
        t = design["rods"][0]
        self.assertEqual(t["hangers"][0]["child_id"], "L")
        self.assertEqual(t["hangers"][0]["pos"], -80)

    def test_blank_rows_are_skipped(self):
        data = seed_form_data()
        # 追加一行全空纸饰
        data["rod-1-orn_count"] = "3"
        data["rod-1-orn-2-pos"] = ""
        data["rod-1-orn-2-weight"] = ""
        design, errors = parse_design_form(data)
        self.assertEqual(errors, [])
        self.assertEqual(len(design["rods"][1]["ornaments"]), 2)

    def test_non_integer_distance_reported(self):
        data = seed_form_data()
        data["rod-0-hole-0-pos"] = "abc"
        _design, errors = parse_design_form(data)
        self.assertTrue(any("整数" in e for e in errors))

    def test_missing_weight_mass_reported(self):
        data = seed_form_data()
        data["weight_a_mass"] = ""
        _design, errors = parse_design_form(data)
        self.assertTrue(any("单枚重量" in e for e in errors))


class AppRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": os.path.join(self.tmp.name, "test.sqlite"),
            "WTF_CSRF_ENABLED": False,
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_redirects_to_plan(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/plan", resp.headers["Location"])

    def test_plan_page_shows_seed_solution(self):
        resp = self.client.get("/plan")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("配重安装单", body)
        self.assertIn("10 克", body)          # 配重总重
        self.assertIn("杆「R」", body)
        self.assertIn("-50", body)            # R 的孔位

    def test_design_page_renders(self):
        resp = self.client.get("/design")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("吊饰设计录入", resp.get_data(as_text=True))

    def test_register_actual_none_and_revoke_recalculates(self):
        # R 杆确认不加配重 → 该杆无法平衡 → 整体无解，安装单撤下但记录保留
        resp = self.client.post("/actual/R", data={"choice": "none"}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("当前条件下无解", body)
        self.assertIn("已确认：", body)  # 实挂记录仍展示
        # 撤销后恢复安装单
        resp = self.client.post("/actual/R/revoke", follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("配重安装单", body)
        self.assertNotIn("当前条件下无解", body)

    def test_register_actual_weight_different_from_plan_is_kept(self):
        # R 杆实挂 B(25g)@-50：力矩 -1250 不能抵消 +500 → 锁定下无解，但记录照实保留
        resp = self.client.post("/actual/R", data={
            "choice": "weight", "weight_type": "1", "hole_pos": "-50",
        }, follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("当前条件下无解", body)
        self.assertIn("已登记实挂", body)
        self.assertIn("B", body)
        # 撤销恢复
        self.client.post("/actual/R/revoke", follow_redirects=True)
        resp = self.client.get("/plan")
        self.assertIn("配重安装单", resp.get_data(as_text=True))

    def test_register_invalid_hole_rejected(self):
        resp = self.client.post("/actual/R", data={
            "choice": "weight", "weight_type": "0", "hole_pos": "999",
        }, follow_redirects=True)
        self.assertIn("配重孔不在该杆上", resp.get_data(as_text=True))

    def test_design_save_and_stale_actual_cleanup(self):
        # 先登记一条 R 的实挂
        self.client.post("/actual/R", data={"choice": "none"})
        # 保存一份删除了 R 杆的新设计（只留 T、L，去掉挂点引用）
        data = FormStub()
        data.update(weight_a_mass="10", weight_a_count="4",
                    weight_b_mass="25", weight_b_count="2")
        data["rod_order"] = "0,1"
        data["rod-0-id"] = "T"
        data["rod-0-weight"] = "8"
        data["rod-0-orn_count"] = "0"
        data["rod-0-hole_count"] = "1"
        data["rod-0-hole-0-pos"] = "60"
        data["rod-0-hanger_count"] = "1"
        data["rod-0-hanger-0-pos"] = "0"
        data["rod-0-hanger-0-child_id"] = "L"
        data["rod-1-id"] = "L"
        data["rod-1-weight"] = "5"
        data["rod-1-orn_count"] = "0"
        data["rod-1-hole_count"] = "0"
        data["rod-1-hanger_count"] = "0"
        resp = self.client.post("/design", data=data, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertNotIn("杆「R」", body)
        # 旧实挂已清理，页面无已确认标记
        self.assertNotIn("已确认实挂", body)

    def test_invalid_design_save_shows_flash_and_keeps_page(self):
        data = seed_form_data()
        data["weight_a_mass"] = "-3"
        resp = self.client.post("/design", data=data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("单枚重量", resp.get_data(as_text=True))

    def test_revoke_unknown_rod_is_noop(self):
        resp = self.client.post("/actual/NOPE/revoke", follow_redirects=True)
        self.assertEqual(resp.status_code, 200)


def load_kv(client, key):
    path = client.application.config["DATABASE"]
    import sqlite3
    conn = sqlite3.connect(path)
    row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    conn.close()
    return json.loads(row[0]) if row else None


class RodIdentityTests(unittest.TestCase):
    """改编号 / 互换编号 / 同号换杆 / 旧单迟到提交 的端到端行为。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": os.path.join(self.tmp.name, "test.sqlite"),
            "WTF_CSRF_ENABLED": False,
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            from app import db
            self.design = db.load_design()
        self.uid = {r["id"]: r["uid"] for r in self.design["rods"]}

    def tearDown(self):
        self.tmp.cleanup()

    def _resave(self, rods):
        d = dict(self.design)
        d["rods"] = rods
        resp = self.client.post("/design", data=form_data_from_design(d),
                                follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_rename_keeps_actual_on_original_rod(self):
        # R 杆登记实挂 A@-50（与安装单一致）
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})
        actual = load_kv(self.client, "actual")
        self.assertEqual(actual[self.uid["R"]], {"type": 0, "hole_pos": -50})

        # R 改编号为 R2，顶杆挂点引用同步更新
        rods = json.loads(json.dumps(self.design["rods"]))
        rods[2]["id"] = "R2"
        for h in rods[0]["hangers"]:
            if h["child_id"] == "R":
                h["child_id"] = "R2"
        body = self._resave(rods).get_data(as_text=True)

        # 实挂仍在原杆（uid 不变）
        actual = load_kv(self.client, "actual")
        self.assertEqual(actual[self.uid["R"]], {"type": 0, "hole_pos": -50})
        new_design = load_kv(self.client, "design")
        self.assertEqual({r["uid"] for r in new_design["rods"]}, set(self.uid.values()))
        r2 = next(r for r in new_design["rods"] if r["id"] == "R2")
        self.assertEqual(r2["uid"], self.uid["R"])
        self.assertIn("R", r2["prev_ids"])
        # 安装单按新编号显示实挂
        self.assertIn("杆「R2」", body)
        self.assertIn("已确认实挂", body)
        self.assertNotIn("杆「R」", body)
        # 库存占用仍为 1 枚 A
        self.assertIn("实挂已占 1 枚", body)

    def test_swap_ids_records_follow_physical_rods(self):
        # L 确认不加配重；R 登记 A@-50
        self.client.post("/actual/L", data={"rod_uid": self.uid["L"], "choice": "none"})
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})

        # L、R 互换显示编号（uid 保持各自不动）
        rods = json.loads(json.dumps(self.design["rods"]))
        rods[1]["id"], rods[2]["id"] = "R", "L"
        # 顶杆挂点引用的是编号，需同步互换
        rods[0]["hangers"][0]["child_id"], rods[0]["hangers"][1]["child_id"] = "L", "R"
        body = self._resave(rods).get_data(as_text=True)

        actual = load_kv(self.client, "actual")
        # 原 L 杆（现编号 R）保留“不加配重”
        self.assertEqual(actual[self.uid["L"]], {"type": None, "hole_pos": None})
        # 原 R 杆（现编号 L）保留 A@-50
        self.assertEqual(actual[self.uid["R"]], {"type": 0, "hole_pos": -50})
        # 页面上现编号 L（原 R 杆）显示砝码实挂，现编号 R（原 L 杆）显示不加配重
        self.assertIn("已登记实挂", body)
        self.assertIn("已确认：<strong>不加配重</strong>", body)
        self.assertIn("实挂已占 1 枚", body)

    def test_same_id_replacement_is_unconfirmed_and_frees_inventory(self):
        # R 登记 A@-50，占用 1 枚库存
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})
        self.assertEqual(load_kv(self.client, "actual").get(self.uid["R"]),
                         {"type": 0, "hole_pos": -50})

        # 删除 R 杆，再添加一根同编号 R（规格完全一样，但 uid 全新）
        from app.identity import new_uid
        rods = json.loads(json.dumps(self.design["rods"]))
        replacement = json.loads(json.dumps(rods[2]))
        replacement["uid"] = new_uid()
        replacement.pop("prev_ids", None)
        rods[2] = replacement
        body = self._resave(rods).get_data(as_text=True)

        actual = load_kv(self.client, "actual")
        self.assertNotIn(self.uid["R"], actual)          # 旧杆实挂不再占用
        self.assertNotIn(replacement["uid"], actual)     # 新杆未确认
        self.assertNotIn("已确认实挂", body)
        self.assertIn("实挂已占 0 枚", body)             # 库存已释放
        # 安装单建议照常给出（新杆需要 A@-50）
        self.assertIn("配重安装单", body)

    def test_stale_form_still_routes_to_original_rod_after_rename(self):
        # R 登记实挂
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})
        # R 改编号为 R2
        rods = json.loads(json.dumps(self.design["rods"]))
        rods[2]["id"] = "R2"
        self._resave(rods)

        # 旧安装单（URL 仍是 /actual/R）带原 uid 提交撤销
        resp = self.client.post("/actual/R/revoke", data={
            "rod_uid": self.uid["R"]}, follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("旧安装单", body)
        self.assertIn("R2", body)
        actual = load_kv(self.client, "actual")
        self.assertNotIn(self.uid["R"], actual)          # 撤销作用于原杆

    def test_stale_form_for_deleted_rod_is_rejected_and_records_kept(self):
        # L 登记不加配重
        self.client.post("/actual/L", data={"rod_uid": self.uid["L"], "choice": "none"})
        # 删除 L（顶杆改为只挂 R）
        rods = json.loads(json.dumps(self.design["rods"]))
        rods = [rods[0], rods[2]]
        rods[0]["hangers"] = [h for h in rods[0]["hangers"] if h["child_id"] != "L"]
        self._resave(rods)
        actual_before = load_kv(self.client, "actual")

        # 旧安装单对已删除杆提交登记
        resp = self.client.post("/actual/L", data={
            "rod_uid": self.uid["L"], "choice": "none"}, follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("请刷新", body)
        self.assertIn("已保留", body)
        # 记录未被改动
        self.assertEqual(load_kv(self.client, "actual"), actual_before)

    def test_stale_form_without_token_uses_id_history(self):
        # R 登记实挂后改编号为 R2
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})
        rods = json.loads(json.dumps(self.design["rods"]))
        rods[2]["id"] = "R2"
        self._resave(rods)

        # 无 token 的旧表单提交：靠 prev_ids 历史找回原杆
        resp = self.client.post("/actual/R/revoke", data={}, follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("旧安装单", body)
        self.assertNotIn(self.uid["R"], load_kv(self.client, "actual"))

    def test_invalid_design_keeps_design_and_actual_untouched(self):
        self.client.post("/actual/R", data={
            "rod_uid": self.uid["R"], "choice": "weight",
            "weight_type": "0", "hole_pos": "-50"})
        design_before = load_kv(self.client, "design")
        actual_before = load_kv(self.client, "actual")

        # 填写有误（编号重复）被退回
        data = form_data_from_design(self.design)
        data["rod-1-id"] = "R"  # 与 rod-2 重号
        resp = self.client.post("/design", data=data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("重复", resp.get_data(as_text=True))
        # 原设计与实挂照旧
        self.assertEqual(load_kv(self.client, "design"), design_before)
        self.assertEqual(load_kv(self.client, "actual"), actual_before)

        # 改正后重新提交，记录仍按原杆处理
        data["rod-1-id"] = "L"
        rods = json.loads(json.dumps(self.design["rods"]))
        rods[2]["id"] = "R3"
        self._resave(rods)
        actual = load_kv(self.client, "actual")
        self.assertEqual(actual[self.uid["R"]], {"type": 0, "hole_pos": -50})


class LegacyMigrationTests(unittest.TestCase):
    """旧版 SQLite（杆无 uid、实挂以编号为键）启动迁移。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.sqlite")
        import sqlite3
        d = seed_design()
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO kv(key, value) VALUES(?, ?)",
                     ("design", json.dumps(d, ensure_ascii=False)))
        # 旧实挂以显示编号 R 为键
        conn.execute("INSERT INTO kv(key, value) VALUES(?, ?)",
                     ("actual", json.dumps({"R": {"type": 0, "hole_pos": -50}})))
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_legacy_data_migrates_to_uid_keys(self):
        app = create_app({"TESTING": True, "DATABASE": self.db_path})
        client = app.test_client()
        design = load_kv(client, "design")
        actual = load_kv(client, "actual")
        for rod in design["rods"]:
            self.assertTrue(rod["uid"])
        r_uid = next(r["uid"] for r in design["rods"] if r["id"] == "R")
        self.assertEqual(actual, {r_uid: {"type": 0, "hole_pos": -50}})
        # 迁移后页面直接显示已确认
        body = client.get("/plan").get_data(as_text=True)
        self.assertIn("已确认实挂", body)
        self.assertIn("实挂已占 1 枚", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
