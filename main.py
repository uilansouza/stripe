"""
Demo Stripe Sandbox
Fluxo: pedido -> PaymentIntent -> confirmacao -> webhook -> pedido confirmado

O que este projeto prova na pratica:
1. Criar PaymentIntent com idempotency key (nao cobra 2x se repetir a requisicao)
2. Confirmar com cartao de teste (pm_card_visa = 4242...)
3. Receber webhook e atualizar o status do pedido (nao confiar so no retorno da tela)
4. Maquina de status do pedido: pending -> paid | failed | cancelled

Rodar:
    uv sync --locked
    cp env.example .env  # preencha STRIPE_SECRET_KEY com sk_test_...
    uv run --locked uvicorn main:app --reload --port 8000

Webhook local (outro terminal):
    stripe listen --forward-to localhost:8000/webhook
    # copie o whsec_... para STRIPE_WEBHOOK_SECRET no .env

Testar:
    uv run --locked python test_payment.py
"""
import os
import uuid
from typing import Dict

import stripe
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

load_dotenv()

stripe.api_key = os.getenv("STRIPE_SECRET_KEY")
WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

app = FastAPI(title="Stripe Sandbox Demo — Uilan")

# "Banco" em memoria so para o demo. Em producao: Postgres + outbox.
orders: Dict[str, dict] = {}


class CreateOrderRequest(BaseModel):
    amount_cents: int = Field(..., gt=0, examples=[2990])
    currency: str = "brl"
    description: str = "Pedido demo"
    # O front gera e reenvia a mesma chave se o usuario clicar 2x / der retry.
    # O Stripe garante: mesma chave + mesmos parametros = mesmo PaymentIntent, sem nova cobranca.
    idempotency_key: str | None = None


class ConfirmRequest(BaseModel):
    # Cartao de teste do Stripe: pm_card_visa (4242 4242 4242 4242)
    # Outros: pm_card_chargeDeclined, pm_card_chargeCustomerFail
    payment_method: str = "pm_card_visa"


@app.get("/health")
def health():
    return {"status": "ok", "stripe_configured": bool(stripe.api_key)}


@app.post("/orders", status_code=201)
def create_order(body: CreateOrderRequest):
    """
    1. Cria o pedido como PENDING (aguardando pagamento).
    2. Cria o PaymentIntent no Stripe, com idempotency key.
    O pedido so vira PAID quando o webhook confirmar.
    """
    if not stripe.api_key:
        raise HTTPException(500, "STRIPE_SECRET_KEY nao configurada. Veja o README.")

    order_id = f"order_{uuid.uuid4().hex[:12]}"
    idem_key = body.idempotency_key or f"order-{order_id}"

    try:
        intent = stripe.PaymentIntent.create(
            amount=body.amount_cents,
            currency=body.currency,
            description=f"{body.description} - {order_id}",
            metadata={"order_id": order_id},
            # Restringe a cartao: sem isso a Stripe habilita metodos com
            # redirect (Pix, boleto, etc.) e o confirm exige return_url.
            payment_method_types=["card"],
            # Se a mesma requisicao for repetida, o Stripe devolve o mesmo intent.
            idempotency_key=idem_key,
        )
    except Exception as e:
        # IdempotencyError: a mesma chave foi usada com parametros diferentes
        # (ex.: rodar o teste 2x com 'demo-001' e um order_id novo).
        # Isso e a protecao funcionando, nao um bug: use outra chave.
        raise HTTPException(409, f"Erro Stripe ({type(e).__name__}): {e}")

    orders[order_id] = {
        "order_id": order_id,
        "status": "pending",  # pending -> paid | failed | cancelled
        "amount_cents": body.amount_cents,
        "currency": body.currency,
        "payment_intent_id": intent.id,
        "client_secret": intent.client_secret,
    }
    return orders[order_id]


@app.get("/orders/{order_id}")
def get_order(order_id: str):
    order = orders.get(order_id)
    if not order:
        raise HTTPException(404, "Pedido nao encontrado")
    return order


@app.post("/orders/{order_id}/confirm")
def confirm_order(order_id: str, body: ConfirmRequest):
    """
    Confirma o pagamento no servidor (fluxo de teste, sem front).
    Em producao o front usa Stripe.js + client_secret; o servidor so
    cria o intent e escuta o webhook. A confirmacao aqui e so para o demo.
    """
    order = orders.get(order_id)
    if not order:
        raise HTTPException(404, "Pedido nao encontrado")
    if order["status"] != "pending":
        raise HTTPException(409, f"Pedido ja esta {order['status']}")

    try:
        intent = stripe.PaymentIntent.confirm(
            order["payment_intent_id"],
            payment_method=body.payment_method,
            # Mesma chave: se confirmar 2x, nao cobra 2x.
            idempotency_key=f"confirm-{order_id}",
        )
    except Exception as e:
        # stripe.error.CardError mudou de lugar na stripe v11;
        # tratar qualquer erro do Stripe como failed, com JSON, nunca 500 vazio.
        orders[order_id]["status"] = "failed"
        orders[order_id]["error"] = getattr(e, "user_message", None) or str(e)
        orders[order_id]["error_type"] = type(e).__name__
        return orders[order_id]

    # Status sincrono (ex.: succeeded) e so um sinal.
    # A fonte da verdade e o webhook payment_intent.succeeded.
    orders[order_id]["stripe_status"] = intent.status
    if intent.status == "succeeded":
        orders[order_id]["status"] = "paid"
    elif intent.status in ("requires_payment_method", "canceled"):
        orders[order_id]["status"] = "failed"
    return orders[order_id]


@app.post("/webhook")
async def webhook(request: Request, stripe_signature: str | None = Header(None)):
    """
    Fonte da verdade do pagamento.
    O usuario pode fechar a tela depois de pagar: o webhook atualiza o pedido.
    Sem assinatura valida (em teste local sem stripe listen), aceita o payload
    e marca como 'unverified' — em producao, SEMPRE validar a assinatura.
    """
    payload = await request.body()
    try:
        if WEBHOOK_SECRET and stripe_signature:
            event = stripe.Webhook.construct_event(payload, stripe_signature, WEBHOOK_SECRET)
            verified = True
        else:
            event = stripe.Event.construct_from(await request.json(), stripe.api_key)
            verified = False
    except Exception as e:
        print(f"Webhook invalido: {e} | secret_configurado={bool(WEBHOOK_SECRET)} | assinatura_presente={bool(stripe_signature)}")
        raise HTTPException(400, f"Webhook invalido: {e}")

    event_type = event["type"]
    data = event["data"]["object"]
    order_id = (data.get("metadata") or {}).get("order_id")

    if order_id and order_id in orders:
        if event_type == "payment_intent.succeeded":
            orders[order_id]["status"] = "paid"
            orders[order_id]["stripe_status"] = "succeeded"
        elif event_type == "payment_intent.payment_failed":
            orders[order_id]["status"] = "failed"
            orders[order_id]["stripe_status"] = "payment_failed"
            err = (data.get("last_payment_error") or {}).get("message")
            if err:
                orders[order_id]["error"] = err

    return {"received": True, "type": event_type, "verified_signature": verified}
