"""纸吊饰配重配平演示应用。"""
from __future__ import annotations

import os

from flask import Flask, flash, redirect, render_template, request, url_for

from . import db
from .forms import parse_design_form
from .identity import reconcile_design, resolve_target
from .solver import solve


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-change-me"),
        DATABASE=os.path.join(app.instance_path, "mobile.sqlite"),
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    @app.route("/")
    def index():
        return redirect(url_for("plan_view"))

    @app.route("/plan", methods=["GET"])
    def plan_view():
        design = db.load_design()
        actual_by_uid = db.load_actual() or {}
        uid_of = {r["id"]: r.get("uid") for r in (design or {}).get("rods", []) if r.get("uid")}
        # solver 以显示编号为键，这里把 uid 键实挂翻译成当前编号键
        actual_by_id = {rid: actual_by_uid[uid] for rid, uid in uid_of.items()
                        if uid in actual_by_uid}
        result = solve(design or {"rods": [], "weights": []}, actual_by_id)
        return render_template(
            "plan.html", result=result, design=design,
            actual=actual_by_id, uid_of=uid_of)

    @app.route("/design", methods=["GET", "POST"])
    def design_edit():
        design = db.load_design()
        if request.method == "POST":
            # 先解析校验；有错则原样回显，设计与实挂均不改动
            parsed, errors = parse_design_form(request.form, design)
            if errors:
                for msg in errors:
                    flash(msg, "error")
                return render_template("design.html", design=design, form_data=request.form)
            # 按稳定 uid 对账杆身份：改号/换号记录跟原杆，删杆释放实挂与库存
            old_actual = db.load_actual() or {}
            parsed, kept_actual = reconcile_design(parsed, design, old_actual)
            removed = len(old_actual) - len(kept_actual)
            db.save_design(parsed)
            db.save_actual(kept_actual)
            if removed:
                flash(f"吊饰设计已保存：{removed} 根杆被删除，其旧实挂记录与库存占用已释放，"
                      "安装单已重新计算。", "ok")
            else:
                flash("吊饰设计已保存，安装单已重新计算。", "ok")
            return redirect(url_for("plan_view"))
        return render_template("design.html", design=design, form_data=None)

    @app.route("/actual/<rod_id>", methods=["POST"])
    def actual_register(rod_id):
        design = db.load_design() or {"rods": []}
        uid, status, current_id = resolve_target(
            rod_id, request.form.get("rod_uid", ""), design)
        if status == "gone":
            flash(f"杆“{rod_id}”已不在当前设计中，该登记未生效；请刷新页面后按新编号操作，"
                  "现有实挂记录均已保留。", "error")
            return redirect(url_for("plan_view"))
        if status == "unknown":
            flash(f"无法确认编号“{rod_id}”现在对应哪根杆，该登记未生效；请刷新页面后重试，"
                  "现有实挂记录均已保留。", "error")
            return redirect(url_for("plan_view"))

        rod = next(r for r in design["rods"] if r["uid"] == uid)
        actual_by_uid = db.load_actual() or {}
        choice = request.form.get("choice", "none")
        if choice == "none":
            actual_by_uid[uid] = {"type": None, "hole_pos": None}
        else:
            try:
                wtype = int(request.form.get("weight_type", ""))
                hole_pos = int(request.form.get("hole_pos", ""))
            except (TypeError, ValueError):
                flash("请选择有效的砝码类型和配重孔。", "error")
                return redirect(url_for("plan_view"))
            if wtype not in (0, 1):
                flash("砝码类型无效。", "error")
                return redirect(url_for("plan_view"))
            valid_holes = {h["pos"] for h in rod["holes"]}
            if hole_pos not in valid_holes:
                flash("所选配重孔不在该杆上。", "error")
                return redirect(url_for("plan_view"))
            actual_by_uid[uid] = {"type": wtype, "hole_pos": hole_pos}
        db.save_actual(actual_by_uid)
        if status == "stale":
            flash(f"该提交来自旧安装单，已按原杆“{current_id}”登记（页面上的编号已变更，"
                  "请刷新查看），安装单已重新计算。", "ok")
        else:
            flash(f"杆“{current_id}”的实挂挂法已登记并重新计算。", "ok")
        return redirect(url_for("plan_view"))

    @app.route("/actual/<rod_id>/revoke", methods=["POST"])
    def actual_revoke(rod_id):
        design = db.load_design() or {"rods": []}
        uid, status, current_id = resolve_target(
            rod_id, request.form.get("rod_uid", ""), design)
        if status == "gone":
            flash(f"杆“{rod_id}”已不在当前设计中，撤销未生效；请刷新页面，现有实挂记录均已保留。",
                  "error")
            return redirect(url_for("plan_view"))
        if status == "unknown":
            flash(f"无法确认编号“{rod_id}”对应哪根杆，撤销未生效；请刷新页面后重试，"
                  "现有实挂记录均已保留。", "error")
            return redirect(url_for("plan_view"))

        actual_by_uid = db.load_actual() or {}
        if uid in actual_by_uid:
            del actual_by_uid[uid]
            db.save_actual(actual_by_uid)
            if status == "stale":
                flash(f"该撤销来自旧安装单，已作用于原杆“{current_id}”（编号已变更，请刷新查看），"
                      "安装单已重新计算。", "ok")
            else:
                flash(f"杆“{current_id}”的确认已撤销，安装单已重新计算。", "ok")
        return redirect(url_for("plan_view"))

    @app.template_filter("signed")
    def signed(value):
        """带正负号的整数显示：0 显示为 0。"""
        try:
            v = int(value)
        except (TypeError, ValueError):
            return value
        return f"{v:+d}" if v != 0 else "0"

    return app
