from lm_companion.database import AccountRepository, connect_database, initialize_database
from lm_companion.models import AccountCreate, AccountType


def test_initialize_database_creates_account_storage(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert "accounts" in tables
    assert "settings" in tables


def test_create_and_list_account(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    repository = AccountRepository(connection)

    account_id = repository.create(
        AccountCreate(
            name="Main",
            account_type=AccountType.MAIN,
            kingdom="123",
            is_primary=True,
        )
    )
    accounts = repository.list_all()

    assert account_id > 0
    assert len(accounts) == 1
    assert accounts[0]["name"] == "Main"
