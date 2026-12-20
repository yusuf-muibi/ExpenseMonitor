import pytest

from app import Expense, User, create_app, db


@pytest.fixture()
def app():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def register(client, username="ada", password="correct horse"):
    return client.post("/register", data={"username": username, "password": password})


def test_pages_require_login(client):
    assert client.get("/").status_code == 302
    assert client.post("/add", data={"name": "x", "amount": "1"}).status_code == 302
    assert client.get("/api/expenses").status_code == 302


def test_register_hashes_the_password_and_logs_in(client, app):
    assert register(client).status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="ada").one()
        assert user.password_hash != "correct horse"
        assert user.check_password("correct horse")
    assert client.get("/").status_code == 200


def test_register_validation(client):
    assert register(client, password="short").status_code == 400
    register(client)
    client.get("/logout")
    assert register(client).status_code == 400


def test_login_and_wrong_password(client):
    register(client)
    client.get("/logout")
    assert client.post("/login", data={"username": "ada", "password": "nope"}).status_code == 401
    assert client.post("/login", data={"username": "ada", "password": "correct horse"}).status_code == 302


def test_add_and_list_expenses(client, app):
    register(client)
    assert client.post("/add", data={"name": "Groceries", "amount": "50.5"}).status_code == 302
    assert b"Groceries" in client.get("/").data
    with app.app_context():
        assert Expense.query.one().amount == 50.5


@pytest.mark.parametrize("name,amount", [("", "5"), ("Rent", "abc"), ("Rent", "-5"), ("Rent", "0"), ("Rent", "nan")])
def test_invalid_expense_is_rejected(client, name, amount):
    register(client)
    assert client.post("/add", data={"name": name, "amount": amount}).status_code == 400


def test_update_and_delete(client, app):
    register(client)
    client.post("/add", data={"name": "Rent", "amount": "800"})
    assert client.post("/update/1", data={"name": "Rent May", "amount": "850"}).status_code == 302
    with app.app_context():
        assert Expense.query.one().name == "Rent May"
    assert client.post("/delete/1").status_code == 302
    with app.app_context():
        assert Expense.query.count() == 0


def test_users_cannot_touch_each_others_expenses(client, app):
    register(client, "ada")
    client.post("/add", data={"name": "Private", "amount": "10"})
    client.get("/logout")
    register(client, "bob")
    assert b"Private" not in client.get("/").data
    assert client.post("/update/1", data={"name": "Hacked", "amount": "1"}).status_code == 404
    assert client.post("/delete/1").status_code == 404
    assert client.get("/api/expenses").get_json() == []
    with app.app_context():
        assert Expense.query.one().name == "Private"


def test_api_add_and_list(client):
    register(client)
    created = client.post("/api/expense", json={"name": "Taxi", "amount": 12})
    assert created.status_code == 201
    assert created.get_json()["name"] == "Taxi"
    assert client.post("/api/expense", json={"name": "Taxi"}).status_code == 400
    assert len(client.get("/api/expenses").get_json()) == 1


def test_unknown_page_uses_the_404_template(client):
    assert client.get("/nope").status_code == 404
