import os
from dataclasses import dataclass, asdict
import uuid
from datetime import datetime, timedelta

from dotenv import load_dotenv
import autogen
from autogen import register_function 
from web3 import Web3

# ============================================================
# 0. 基础配置：加载 API Key，配置 LLM
# ============================================================

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise RuntimeError("请在 .env 文件中设置 OPENAI_API_KEY=你的key")
# Web3 / 测试网相关配置
WEB3_RPC_URL = os.getenv("WEB3_RPC_URL")
WEB3_CHAIN_ID = int(os.getenv("WEB3_CHAIN_ID", "11155111"))

WEB3_PAYER_ADDRESS = os.getenv("WEB3_PAYER_ADDRESS")
WEB3_PAYER_PRIVATE_KEY = os.getenv("WEB3_PAYER_PRIVATE_KEY")
WEB3_PAYEE_ADDRESS = os.getenv("WEB3_PAYEE_ADDRESS")
WEB3_TRANSFER_AMOUNT_ETH = float(os.getenv("WEB3_TRANSFER_AMOUNT_ETH", "0.001"))

if not WEB3_RPC_URL:
    raise RuntimeError("请在 .env 中配置 WEB3_RPC_URL")

# 初始化 Web3
w3 = Web3(Web3.HTTPProvider(WEB3_RPC_URL))
if not w3.is_connected():
    raise RuntimeError("Web3 连接失败，请检查 WEB3_RPC_URL 是否正确，以及网络是否可访问。")

# 映射你的业务账户ID -> 链上地址（先只支持 alice/bob）
ACCOUNT_TO_WEB3_ADDRESS = {
    "alice": WEB3_PAYER_ADDRESS,
    "bob": WEB3_PAYEE_ADDRESS,
}

config_list = [
    {
        "model": "gpt-4o-mini",   # 换成你账号里有权限的模型
        "api_key": OPENAI_API_KEY,
    }
]

llm_config = {
    "config_list": config_list,
    "temperature": 0.2,
}

# ============================================================
# 1. AP2 风格的数据结构：Mandate + PaymentIntent
#    （现在先在内存里模拟，后面可以换成 Google AP2 真调用）
# ============================================================

@dataclass
class Mandate:
    id: str
    user_id: str           # 授权用户（例如 payer: "alice"）
    agent_id: str          # 被授权的 agent（例如 "payment_orchestrator"）
    merchant_id: str       # 商户 ID（例如 "bob" 或 "merchant_001"）
    currency: str
    max_amount: float      # 单笔最大授权金额
    expires_at: str        # ISO 时间字符串
    status: str            # ACTIVE / REVOKED / EXPIRED


@dataclass
class PaymentIntent:
    id: str
    mandate_id: str
    payer_id: str
    payee_id: str
    amount: float
    currency: str
    description: str       # 支付用途，比如 "项目咨询费" / "Order #123"
    status: str            # CREATED / APPROVED / REJECTED / EXECUTED / FAILED
    created_at: str


# 用内存 dict 模拟 AP2 后端存储
MANDATES: dict[str, Mandate] = {}
PAYMENT_INTENTS: dict[str, PaymentIntent] = {}


def create_mandate_for_user(
    user_id: str,
    agent_id: str,
    merchant_id: str,
    currency: str,
    max_amount: float,
    valid_days: int = 30,
) -> dict:
    """
    创建一个简单的 Mandate,并保存在内存中。
    未来如果接 Google AP2,这里的逻辑可以替换成调用 AP2 的 REST API.
    """
    mandate_id = f"mandate_{uuid.uuid4().hex[:8]}"
    expires_at = (datetime.utcnow() + timedelta(days=valid_days)).isoformat() + "Z"
    m = Mandate(
        id=mandate_id,
        user_id=user_id,
        agent_id=agent_id,
        merchant_id=merchant_id,
        currency=currency,
        max_amount=max_amount,
        expires_at=expires_at,
        status="ACTIVE",
    )
    MANDATES[mandate_id] = m
    return asdict(m)


def get_active_mandate(user_id: str, merchant_id: str, currency: str) -> dict:
    """
    按 user/merchant/currency 查找一个 ACTIVE 的 Mandate。
    找不到就返回 {}。
    """
    for m in MANDATES.values():
        if (
            m.user_id == user_id
            and m.merchant_id == merchant_id
            and m.currency == currency
            and m.status == "ACTIVE"
        ):
            # 可以在这里补充 expires_at 过期判断
            return asdict(m)
    return {}


def ap2_create_payment_intent(
    mandate_id: str,
    payer_id: str,
    payee_id: str,
    amount: float,
    currency: str,
    description: str,
) -> dict:
    """
    创建一个 AP2 风格的 PaymentIntent,并保存在内存中。
    """
    if mandate_id not in MANDATES:
        return {"error": "mandate_not_found"}

    pid = f"pi_{uuid.uuid4().hex[:8]}"
    now = datetime.utcnow().isoformat() + "Z"
    pi = PaymentIntent(
        id=pid,
        mandate_id=mandate_id,
        payer_id=payer_id,
        payee_id=payee_id,
        amount=amount,
        currency=currency,
        description=description,
        status="CREATED",
        created_at=now,
    )
    PAYMENT_INTENTS[pid] = pi
    return asdict(pi)


def ap2_update_intent_status(intent_id: str, new_status: str) -> dict:
    """
    更新 PaymentIntent 的状态.
    """
    pi = PAYMENT_INTENTS.get(intent_id)
    if not pi:
        return {"error": "payment_intent_not_found"}

    pi.status = new_status
    PAYMENT_INTENTS[intent_id] = pi
    return asdict(pi)


# ============================================================
# 2. 假装的“银行 / Web3 支付后台”数据（和你原来保持一致）
# ============================================================

ACCOUNTS = {
    "alice": {"currency": "USDC", "balance": 1000.0, "daily_limit": 500.0},
    "bob":   {"currency": "USDC", "balance": 200.0,  "daily_limit": 999999.0},
}

SANCTION_LIST = {"evil_corp", "bad_guy"}  # 简单黑名单


def get_account_info(account_id: str) -> dict:
    """Return basic info (currency, balance, daily_limit) for an account."""
    if account_id not in ACCOUNTS:
        return {"exists": False, "account_id": account_id}
    info = ACCOUNTS[account_id].copy()
    info["exists"] = True
    info["account_id"] = account_id
    return info


def check_sanctions(party_id: str) -> bool:
    """Return True if the party is on a simple sanction / blacklist."""
    return party_id in SANCTION_LIST

def evaluate_risk(
    payer_exists: bool,
    payee_exists: bool,
    payer_balance: float,
    payer_daily_limit: float,
    amount: float,
    payer_sanctioned: bool,
    payee_sanctioned: bool,
    mandate_max_amount: float = None,
) -> dict:
    # 基础存在性
    if not payer_exists or not payee_exists:
        return {"decision": "REJECT", "reason_code": "account_not_found"}

    # 制裁
    if payer_sanctioned or payee_sanctioned:
        return {"decision": "REJECT", "reason_code": "sanction_hit"}

    # 余额
    if payer_balance < amount:
        return {"decision": "REJECT", "reason_code": "insufficient_funds"}

    # 日限额
    if amount > payer_daily_limit:
        return {"decision": "REJECT", "reason_code": "daily_limit_exceeded"}

    # mandate 限额（如果提供了）
    if mandate_max_amount is not None and amount > mandate_max_amount:
        return {"decision": "REJECT", "reason_code": "mandate_limit_exceeded"}

    return {"decision": "APPROVE", "reason_code": "ok"}


def simulate_payment(
    payer: str,
    payee: str,
    amount: float,
    currency: str,
) -> dict:
    """
    On-chain payment execution (测试网版本)：
    1. 先用本地账户表 ACCOUNTS 做一遍余额 / 币种检查（相当于银行账本）。
    2. 然后用 Web3 在测试网上发起一笔原生 ETH 转账，金额由 WEB3_TRANSFER_AMOUNT_ETH 控制。
       注意：这里高层金额单位仍然是 USDC，链上用的是测试网 ETH，先作为 demo rail。
    3. 继续更新内存里的 ACCOUNTS 余额，方便后续风控演示。

    返回：
      - status: "success" / "failed"
      - tx_id:  链上交易哈希（若成功）
      - 以及本地账本中的新余额。
    """

    # ---------- 1. 本地账本检查（和原来一样） ----------
    payer_info = ACCOUNTS.get(payer)
    payee_info = ACCOUNTS.get(payee)

    if payer_info is None or payee_info is None:
        return {
            "status": "failed",
            "reason": "payer_or_payee_not_found",
        }

    if payer_info["currency"] != currency or payee_info["currency"] != currency:
        return {
            "status": "failed",
            "reason": "currency_mismatch",
        }

    if payer_info["balance"] < amount:
        return {
            "status": "failed",
            "reason": "insufficient_funds_at_execution",
        }

    # ---------- 2. 映射到账户的链上地址 ----------
    from_addr = ACCOUNT_TO_WEB3_ADDRESS.get(payer)
    to_addr = ACCOUNT_TO_WEB3_ADDRESS.get(payee)

    if not from_addr or not to_addr:
        return {
            "status": "failed",
            "reason": "missing_web3_address_mapping",
        }

    if not WEB3_PAYER_PRIVATE_KEY:
        return {
            "status": "failed",
            "reason": "missing_private_key",
        }

    # ---------- 3. 构造并签名链上转账交易 ----------
    try:
        value_wei = Web3.to_wei(WEB3_TRANSFER_AMOUNT_ETH, "ether")
        nonce = w3.eth.get_transaction_count(from_addr)

        tx = {
            "from": from_addr,
            "to": to_addr,
            "value": value_wei,
            "nonce": nonce,
            "gas": 21000,
            "gasPrice": w3.eth.gas_price,
            "chainId": WEB3_CHAIN_ID,
        }

        signed_tx = w3.eth.account.sign_transaction(tx, WEB3_PAYER_PRIVATE_KEY)

        raw = getattr(signed_tx, "rawTransaction", None)
        if raw is None:
            raw = getattr(signed_tx, "raw_transaction", None)

        if raw is None:
            return {
                "status": "failed",
                "reason": "web3_error: signed transaction missing raw bytes",
            }

        tx_hash = w3.eth.send_raw_transaction(raw)
        tx_hash_hex = tx_hash.hex() 
        if not tx_hash_hex.startswith("0x"):
            tx_hash_hex = "0x" + tx_hash_hex

    except Exception as e:
        return {
            "status": "failed",
            "reason": f"web3_error: {e}",
        }

    # ---------- 4. 更新本地账本余额（保持你原来的行为） ----------
    payer_info["balance"] -= amount
    payee_info["balance"] += amount

    return {
        "status": "success",
        "tx_id": tx_hash_hex,
        "payer": payer,
        "payee": payee,
        "amount": amount,
        "currency": currency,
        "payer_new_balance": payer_info["balance"],
        "payee_new_balance": payee_info["balance"],
        "onchain_value_eth": WEB3_TRANSFER_AMOUNT_ETH,
    }


# ============================================================
# 3. 定义各个 Agent（在你原来基础上插入 AP2 Adapter）
# ============================================================

# 3.1 UserProxy：你本人（人类在回路）
user = autogen.UserProxyAgent(
    name="user",
    human_input_mode="TERMINATE",      # ALWAYS每轮都可以确认，调试方便 ,现在TERMINATE跑一遍
    code_execution_config=False,
)

# 3.2 PaymentPlanner：解析用户意图，形成结构化支付请求
payment_planner = autogen.AssistantAgent(
    name="payment_planner",
    llm_config=llm_config,
    system_message=(
        "You are a payment planning agent for a banking/Web3 payment platform. "
        "Your job is to read the user's natural language request and produce a "
        "clear, structured payment request.\n"
        "Always explicitly identify: payer_id, payee_id, amount (float), "
        "currency (e.g., USDC), and a short purpose.\n"
        "Treat payee_id as the merchant_id for AP2.\n"
        "Respond in Chinese with a concise description plus a JSON block summarizing the request, "
        "including fields: payer_id, payee_id, amount, currency, purpose."
    ),
)

# 3.2.5 AP2 Adapter：把内部支付请求转成 AP2 PaymentIntent
ap2_adapter = autogen.AssistantAgent(
    name="ap2_adapter",
    llm_config=llm_config,
    system_message=(
        "You are an AP2 adapter agent. "
        "You receive a structured payment request from payment_planner. "
        "You MUST:\n"
        "1) Extract payer_id, payee_id, amount, currency, purpose from the planner's JSON.\n"
        "2) Treat payer_id as user_id, payee_id as merchant_id.\n"
        "3) First try get_active_mandate(user_id, merchant_id, currency).\n"
        "   - If no active mandate exists, call create_mandate_for_user with a reasonable max_amount "
        "     (e.g., 2x the requested amount).\n"
        "4) Use ap2_create_payment_intent to create a payment intent for this payment.\n"
        "5) Reply in Chinese with a short explanation and include a JSON block named 'payment_intent', "
        "   which contains at least: id, mandate_id, payer_id, payee_id, amount, currency, description, status.\n"
        "6) Reply in final JSON with mandate.max_amount,like:\n"
        "{mandate: {\"id\":\"...\",\"max_amount\":400.0, \"...\": \"...\"},\n"
        "payment_intent: {\"id\":\"pi_xxx\",\"amount\":200.0,\"status\":\"CREATED\", \"...\": \"...\"}\n"
        "}"
    ),
)

# 3.3 RiskChecker：调用工具做余额、限额、黑名单检查 + 更新 PaymentIntent 状态
risk_checker = autogen.AssistantAgent(
    name="risk_checker",
    llm_config=llm_config,
    system_message=(
        "After you obtain payer/payee account info and sanctions results, you MUST call the tool evaluate_risk.\n"
        "Then:\n"
        "- If evaluate_risk returns APPROVE, call ap2_update_payment_intent_status_risk(intent_id, \"APPROVED\").\n"
        "- If evaluate_risk returns REJECT, call ap2_update_payment_intent_status_risk(intent_id, \"REJECTED\").\n"
        "\n"
        "IMPORTANT HARD RULES:\n"
        "- You are NOT allowed to set REJECTED unless you can point to at least ONE specific failing rule with numeric evidence.\n"
        "- If all checks pass, you MUST APPROVE.\n"
        "- When you choose REJECT, you MUST output a JSON object with:\n"
        "  { \"decision\": \"REJECT\", \"reason_code\": \"...\", \"evidence\": \"...\" }\n"
        "  where evidence includes actual numbers (balance, daily_limit, amount, mandate_max_amount) or sanction=true.\n"
        "- If you cannot find a failing rule, you MUST APPROVE.\n"
        "\n"
        "You MUST:\n"
        "1) Use tools to check:\n"
        "   - payer's account info and balance\n"
        "   - payee's account info\n"
        "   - whether payer or payee is on the sanction list\n"
        "2) Compare the payment amount with the account's daily_limit and the mandate's max_amount "
        "   (if the mandate JSON is available).\n"
        "3) Decide APPROVE or REJECT for this payment intent.\n"
        "4) Call ap2_update_payment_intent_status_risk to set the intent status to APPROVED or REJECTED.\n"
        "5) Reply in Chinese with a short explanation, explicitly stating: DECISION: APPROVE or DECISION: REJECT.\n"
        "If and only if any of the following conditions is true, you MUST REJECT:\n"
        "- payer or payee account does not exist\n"
        "- insufficient balance\n"
        "- amount exceeds daily_limit\n"
        "- amount exceeds mandate.max_amount (if mandate is provided)\n"
        "- payer or payee is sanctioned\n"
        "Otherwise, you MUST APPROVE."
    ),
)

# 3.4 Executor：只负责在 APPROVED 后调用 simulate_payment + 更新 PaymentIntent
executor = autogen.AssistantAgent(
    name="executor",
    llm_config=llm_config,
    system_message=(
        "You MUST NOT set status to APPROVED or REJECTED. Only risk_checker can approve/reject.\n" 
        "After you run simulate_payment, you MUST call ap2_update_payment_intent_status_exec with:\n"
        "- new_status=\"EXECUTED\" if payment succeeded\n"
        "- new_status=\"FAILED\" if payment failed\n"
        "You are a payment execution agent. "
        "You MUST first read the latest AP2 payment_intent and the risk_checker's decision.\n"
        "Only proceed with execution if:\n"
        "  - The risk_checker explicitly said DECISION: APPROVE, and\n"
        "  - The payment intent status is APPROVED.\n"
        "When executing, you MUST call the simulate_payment tool with the "
        "payer_id, payee_id, amount, and currency from the approved request.\n"
        "After execution, call ap2_update_payment_intent_status_exec to set it to EXECUTED.\n"
        "Finally, summarize the result in Chinese, including tx_id and new balances if available.\n"
        "If risk was not approved, or the intent is not APPROVED, do NOT execute and explain why."
    ),
)

# ============================================================
# 4. 注册工具：账务工具 + AP2 工具 + 执行工具
#    （沿用你原来的 caller/executor 模式）
# ============================================================

# 4.1 风控要用到的工具
tool_get_account_info = register_function(
    get_account_info,
    caller=risk_checker,
    executor=risk_checker,
    name="get_account_info",
    description=(
        "Get basic account info (exists, currency, balance, daily_limit) "
        "for a given account_id (e.g., 'alice', 'bob')."
    ),
)

tool_check_sanctions = register_function(
    check_sanctions,
    caller=risk_checker,
    executor=risk_checker,
    name="check_sanctions",
    description="Check if a party_id is on a simple sanction / blacklist.",
)

# 4.2 执行层的工具（模拟支付）
tool_simulate_payment = register_function(
    simulate_payment,
    caller=executor,
    executor=executor,
    name="simulate_payment",
    description=(
        "Simulate executing a payment from payer to payee in given currency. "
        "Returns a dict with status and a fake tx_id if success."
    ),
)

# 4.3 AP2 相关工具（交给 AP2 adapter / risk_checker / executor 使用）

tool_create_mandate = register_function(
    create_mandate_for_user,
    caller=ap2_adapter,
    executor=ap2_adapter,
    name="create_mandate_for_user",
    description=(
        "Create an ACTIVE mandate for a given user_id, agent_id, merchant_id, "
        "currency, and max_amount. Returns the mandate object."
    ),
)

tool_get_active_mandate = register_function(
    get_active_mandate,
    caller=ap2_adapter,
    executor=ap2_adapter,
    name="get_active_mandate",
    description=(
        "Get an ACTIVE mandate for user_id, merchant_id, currency, or {} if none."
    ),
)

tool_ap2_create_pi = register_function(
    ap2_create_payment_intent,
    caller=ap2_adapter,
    executor=ap2_adapter,
    name="ap2_create_payment_intent",
    description=(
        "Create an AP2-like payment intent for a given mandate_id and payment details."
    ),
)

# risk_checker 用来把 PaymentIntent 标记为 APPROVED / REJECTED
tool_ap2_update_pi_status_for_risk = register_function(
    ap2_update_intent_status,
    caller=risk_checker,
    executor=risk_checker,
    name="ap2_update_payment_intent_status_risk",
    description="Update the status of an AP2-like payment intent(risk).",
)

# executor 用来把 PaymentIntent 标记为 EXECUTED / FAILED
tool_ap2_update_pi_status_for_exec = register_function(
    ap2_update_intent_status,
    caller=executor,
    executor=executor,
    name="ap2_update_payment_intent_status_exec",
    description="Update the status of an AP2-like payment intent(executor).",
)

tool_evaluate_risk = register_function(
    evaluate_risk,
    caller=risk_checker,
    executor=risk_checker,
    name="evaluate_risk",
    description="Deterministic risk decision. Returns APPROVE/REJECT with reason_code."
)


# ============================================================
# 5. 创建 GroupChat，让这些 Agent 一起协作
# ============================================================

groupchat = autogen.GroupChat(
    agents=[user, payment_planner, ap2_adapter, risk_checker, executor],
    messages=[],
    max_round=40, 
    #speaker_selection_method="round_robin",
)

manager = autogen.GroupChatManager(
    groupchat=groupchat,
    llm_config=llm_config,
)

# ============================================================
# 6. 入口：由 user 发起一笔“支付请求”
# ============================================================

if __name__ == "__main__":
    # 这里你可以修改金额 / 账户，看看风控 / Mandate / Intent 的不同结果/模拟按照 AP2 风格流程来处理
    # 先做支付规划，然后由 AP2 adapter 建立支付授权和 payment intent,
    # 再由风控 agent 审核，最后由执行 agent 决定是否扣款。
    user.initiate_chat(
        manager,
        message=(
            "我想从账户 alice 给 bob 支付 200 USDC,"
            "作为项目咨询费："
            "请帮我处理这笔支付."
        ),
    )
