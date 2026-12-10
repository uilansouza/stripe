# Stripe Sandbox Demo

Projeto pequeno em FastAPI + Stripe, só com chaves de **teste** (`sk_test_...`), para praticar integração com Stripe em sandbox.

> **Escopo e uso em produção**
>
> Este projeto é uma prova de conceito (PoC) que demonstra a integração com o Stripe em ambiente de testes. Em produção, o fluxo deve ser integrado à infraestrutura de mensageria da aplicação para processar eventos de pagamento de forma assíncrona, com retentativas e tratamento de falhas.

## O que ele cobre

| O que o codigo faz | Onde está no código |
|---|---|
| Carrinho → pedido → pagamento → e-mail | `POST /orders` cria o pedido `pending`, só vira `paid` no webhook |
| Erro no pagamento: síncrono vs assíncrono | `confirm` retorna `failed` na hora; webhook atualiza depois, mesmo com a tela fechada |
| Idempotência | `idempotency_key` no `PaymentIntent.create` e no `confirm` — repetir não cobra 2x |
| REST correto | `POST /orders`, `GET /orders/{id}`, `DELETE` seria `/orders/{id}`, sem verbo na URL, recurso no plural |
| Webhook como fonte da verdade | `POST /webhook` valida a assinatura e atualiza o status |

## Passo a passo

### 1. Chave de teste
1. Crie/conta em https://dashboard.stripe.com (modo Test, sem cartão real)
2. Developers → API keys → copie a **Secret key** `sk_test_...`
3. `cp env.example .env` e cole a chave em `STRIPE_SECRET_KEY`

### 2. Rodar a API
```bash
uv sync --locked
uv run --locked uvicorn main:app --reload --port 8000
# http://localhost:8000/health
```

### 3. Webhook local (outro terminal)
```bash
# Instale a Stripe CLI: https://docs.stripe.com/stripe-cli
stripe login
stripe listen --forward-to localhost:8000/webhook
# Copie o whsec_... exibido para STRIPE_WEBHOOK_SECRET no .env e reinicie a API
```

### 4. Testar o fluxo
```bash
uv run --locked python test_payment.py
```

Cartões de teste do Stripe:
- Aprovado: `4242 4242 4242 4242` (`pm_card_visa`)
- Recusado: `4000 0000 0000 0002` (`pm_card_chargeDeclined`)
- 3DS: `4000 0025 0000 3155`

## O que foi feito

> "Integrei Stripe em sandbox: crio o pedido como pendente, crio o PaymentIntent com idempotency key, confirmo com cartão de teste e só confirmo o pedido no webhook `payment_intent.succeeded`. Se o pagamento falhar, o pedido fica `failed` e o usuário pode tentar de novo com outro método, sem dupla cobrança. Em produção eu faria o mesmo, com a chave no cofre de segredos e o webhook validado pela assinatura."

## O que NÃO fazer em produção
- Nunca expor `sk_test_` / `sk_live_` no front ou no repo — só no servidor, via variável de ambiente.
- Nunca confiar só no retorno da tela: o webhook é a fonte da verdade.
- Nunca cobrar sem idempotency key em retry.
