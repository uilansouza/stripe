"""
Teste end-to-end (sandbox, sem cobrar de verdade):
1. Cria pedido de R$ 29,90 -> PaymentIntent pending
2. Confirma com cartao de teste pm_card_visa (4242...)
3. Confirma de novo com a mesma idempotency key -> nao cobra 2x (409, ja esta paid)
4. Testa cartao recusado (pm_card_chargeDeclined) -> failed

Importante: a idempotency key precisa ser UNICA por pedido.
Se rodar o teste 2x com a mesma chave 'demo-{run_id}-001', a Stripe rejeita com
IdempotencyError, porque o order_id (que vai no metadata) mudou.
Isso e a protecao funcionando, nao um bug.

Rodar com a API no ar:
    uvicorn app.main:app --reload --port 8000
    python test_payment.py
"""
import uuid

import requests

BASE = "http://localhost:8000"


def main():
    # Chave unica por execucao, para nao colidir com a execucao anterior.
    run_id = uuid.uuid4().hex[:8]
    key1 = f"demo-{run_id}-001"
    key2 = f"demo-{run_id}-002"

    # 1. Cria pedido
    r = requests.post(f"{BASE}/orders", json={
        "amount_cents": 2990,
        "currency": "brl",
        "description": "Pedido demo",
        "idempotency_key": key1,
    })
    r.raise_for_status()
    order = r.json()
    print("Pedido criado:", order)
    oid = order["order_id"]

    # 2. Confirma com cartao de teste aprovado
    r = requests.post(f"{BASE}/orders/{oid}/confirm",
                      json={"payment_method": "pm_card_visa"})
    print("Confirmado (visa):", r.status_code, r.text[:500])

    # 3. Tenta confirmar de novo -> deve dar 409, pedido ja esta paid
    r = requests.post(f"{BASE}/orders/{oid}/confirm",
                      json={"payment_method": "pm_card_visa"})
    print("Segunda confirmacao (esperado 409):", r.status_code, r.text[:300])

    # 4. Pedido com cartao recusado
    r = requests.post(f"{BASE}/orders", json={
        "amount_cents": 1990, "currency": "brl",
        "description": "Pedido recusado", "idempotency_key": key2,
    })
    r.raise_for_status()
    order2 = r.json()
    r = requests.post(f"{BASE}/orders/{order2['order_id']}/confirm",
                      json={"payment_method": "pm_card_chargeDeclined"})
    print("Confirmado (recusado):", r.status_code, r.text[:500])


if __name__ == "__main__":
    main()
