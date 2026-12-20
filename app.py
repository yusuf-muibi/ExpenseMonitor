import os
import shutil
from datetime import datetime, timezone

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    expenses = db.relationship("Expense", backref="owner", cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date_created = db.Column(db.DateTime, default=utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "amount": self.amount,
            "date_created": self.date_created.strftime("%Y-%m-%d %H:%M:%S"),
        }


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def parse_expense(name, amount):
    """Return (name, amount) cleaned up, or None when the input is not valid."""
    name = (name or "").strip()
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return None
    if not name or len(name) > 100 or amount <= 0 or amount != amount or amount == float("inf"):
        return None
    return name, round(amount, 2)


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///expenses.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    if config:
        app.config.update(config)

    db.init_app(app)
    login_manager.init_app(app)

    @app.route("/")
    @login_required
    def index():
        expenses = (Expense.query.filter_by(user_id=current_user.id)
                    .order_by(Expense.date_created.desc()).all())
        return render_template("index.html", expenses=expenses)

    def owned_expense_or_404(expense_id):
        expense = db.session.get(Expense, expense_id)
        if expense is None or expense.user_id != current_user.id:
            abort(404)
        return expense

    @app.route("/add", methods=["POST"])
    @login_required
    def add_expense():
        parsed = parse_expense(request.form.get("name"), request.form.get("amount"))
        if parsed is None:
            return render_template("400.html"), 400
        db.session.add(Expense(name=parsed[0], amount=parsed[1], user_id=current_user.id))
        db.session.commit()
        return redirect(url_for("index"))

    @app.route("/update/<int:id>", methods=["POST"])
    @login_required
    def update_expense(id):
        expense = owned_expense_or_404(id)
        parsed = parse_expense(request.form.get("name"), request.form.get("amount"))
        if parsed is None:
            return render_template("400.html"), 400
        expense.name, expense.amount = parsed
        db.session.commit()
        return redirect(url_for("index"))

    @app.route("/delete/<int:id>", methods=["POST"])
    @login_required
    def delete_expense(id):
        db.session.delete(owned_expense_or_404(id))
        db.session.commit()
        return redirect(url_for("index"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        error = None
        if request.method == "POST":
            username = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""
            if not username or len(username) > 150:
                error = "Choose a username of up to 150 characters."
            elif len(password) < 8:
                error = "Use a password of at least 8 characters."
            elif User.query.filter_by(username=username).first():
                error = "That username is taken."
            else:
                user = User(username=username)
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                login_user(user)
                return redirect(url_for("index"))
        return render_template("register.html", error=error), (400 if error else 200)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            user = User.query.filter_by(username=request.form.get("username")).first()
            if user and user.check_password(request.form.get("password") or ""):
                login_user(user)
                return redirect(url_for("index"))
            error = "Invalid username or password."
        return render_template("login.html", error=error), (401 if error else 200)

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("login"))

    @app.route("/api/expenses", methods=["GET"])
    @login_required
    def get_expenses():
        expenses = Expense.query.filter_by(user_id=current_user.id).all()
        return jsonify([expense.to_dict() for expense in expenses])

    @app.route("/api/expense", methods=["POST"])
    @login_required
    def api_add_expense():
        data = request.get_json(silent=True) or {}
        parsed = parse_expense(data.get("name"), data.get("amount"))
        if parsed is None:
            return jsonify({"error": "name and a positive amount are required"}), 400
        expense = Expense(name=parsed[0], amount=parsed[1], user_id=current_user.id)
        db.session.add(expense)
        db.session.commit()
        return jsonify(expense.to_dict()), 201

    @app.errorhandler(404)
    def not_found(e):
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def server_error(e):
        return render_template("500.html"), 500

    with app.app_context():
        db.create_all()

    return app


def backup_database(app):
    """Copy the SQLite file next to itself once a day (only for the default SQLite setup)."""
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite:///") or uri.endswith(":memory:"):
        return
    path = os.path.join(app.instance_path, uri.replace("sqlite:///", "", 1))
    if os.path.exists(path):
        shutil.copy(path, path + ".bak")


app = create_app()

if __name__ == "__main__":
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler()
    scheduler.add_job(backup_database, "interval", hours=24, args=[app])
    scheduler.start()
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
