"""Switching Minty -> Xero -> Minty during onboarding (TESTING 2026-12-29, Company of Friends).

Choosing Xero takes away the accounts Minty made (``_clear_own_chart``, owner 2026-11-11), so the
steps after Accounting Setup lose what they were saved with: Petty Cash's and Payment Request's
account codes. Switching back adds only the hidden system rows and the sales accounts. The wizard
still landed on the step it was saved at (8, with Complete), and Complete checked no petty cash
code on the Minty path.

- A real change of mode pulls the saved step back to Accounting Setup (4) when it was past it;
  choosing the same mode again leaves it.
- On the Minty path, Petty Cash's step is done once its opening balance is saved AND at least one
  petty cash account code is ticked.
- Finalize refuses a Minty company with Petty Cash and no ticked code, pointing at its step.
"""

import datetime

import pytest
from minty_db.models import AccountModule, Entity, EntityPettycashSettings

from onboarding.services import accounting, state
from tests.conftest import requires_postgres, typed

MODE = "/api/onboarding/accounting/mode"


def _mode(client, auth, entity, mode):
    return client.post(MODE, {"entity_id": str(entity.id), "mode": mode},
                       content_type="application/json", **auth)


@pytest.fixture
def minty(client, auth, entity):
    typed(entity)
    assert _mode(client, auth, entity, "minty").status_code == 200
    Entity.objects.filter(id=entity.id).update(business_type="retail", uses_sales_cash=False,
                                                sells_electronic=False, sells_delivery=False)
    entity.refresh_from_db()
    return entity


def _saved_step(entity):
    return Entity.objects.get(id=entity.id).onboarding_saved_step


def _expense(entity, code="6100", name="Cleaning"):
    return accounting._create(None, entity, code, name, "expense", None, source="template",
                              modules=(True, True))


def _opening(entity):
    EntityPettycashSettings.objects.update_or_create(
        entity_id=entity.id, defaults={"start_date": datetime.date(2026, 11, 1)})


# ---- the saved step -------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("switch", [("minty", "xero"), ("xero", "minty")])
def test_changing_the_mode_sends_the_wizard_back_to_accounting_setup(client, auth, entity, switch):
    typed(entity)
    first, second = switch
    assert _mode(client, auth, entity, first).status_code == 200
    Entity.objects.filter(id=entity.id).update(onboarding_saved_step=8)

    assert _mode(client, auth, entity, second).status_code == 200

    assert _saved_step(entity) == 4


@pytest.mark.django_db
def test_choosing_the_same_mode_again_keeps_the_saved_step(client, auth, minty):
    Entity.objects.filter(id=minty.id).update(onboarding_saved_step=8)

    assert _mode(client, auth, minty, "minty").status_code == 200

    assert _saved_step(minty) == 8


@pytest.mark.django_db
def test_a_change_before_accounting_setup_was_passed_keeps_the_saved_step(client, auth, entity):
    typed(entity)
    assert _mode(client, auth, entity, "minty").status_code == 200
    Entity.objects.filter(id=entity.id).update(onboarding_saved_step=3)

    assert _mode(client, auth, entity, "xero").status_code == 200

    assert _saved_step(entity) == 3


# ---- resume ---------------------------------------------------------------------------------------


@requires_postgres
@pytest.mark.django_db
def test_a_minty_company_with_its_opening_balance_but_no_petty_cash_code_resumes_at_petty_cash(
    user, minty, enable_module
):
    enable_module(minty, "PETTY_CASH")
    _opening(minty)
    assert state.get_onboarding_state(user.id, minty)["current_step"] == 5

    _expense(minty)  # step 4 / Petty Cash Settings' Account Code ticks it for Petty Cash
    assert state.get_onboarding_state(user.id, minty)["current_step"] == 3


@requires_postgres
@pytest.mark.django_db
def test_an_unticked_petty_cash_code_does_not_count(user, minty, enable_module):
    enable_module(minty, "PETTY_CASH")
    _opening(minty)
    account = _expense(minty)
    AccountModule.objects.filter(account_id=account.id, module_code="PETTY_CASH").update(is_active=False)

    assert state.get_onboarding_state(user.id, minty)["current_step"] == 5


# ---- finalize -------------------------------------------------------------------------------------


@requires_postgres
@pytest.mark.django_db
def test_finalize_refuses_a_minty_company_with_no_petty_cash_code(minty, enable_module):
    from onboarding.api_billing import setup_gaps

    enable_module(minty, "PETTY_CASH")
    _opening(minty)
    assert setup_gaps(minty) == [{"step": 6, "message": "Tick at least one petty cash account code."}]

    _expense(minty)
    assert setup_gaps(minty) == []
