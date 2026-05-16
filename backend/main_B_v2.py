import os
import uuid
import asyncio
from typing import Optional, Dict
from dotenv import load_dotenv
import autogen
from autogen import register_function
from web3 import Web3
import requests

# 导入桥接工具
from .tx_bridge import get_tx_hash, set_tx_hash

load_dotenv()

# --- 基础配置 ---
config_list = [{"model": "gpt-4o-mini", "api_key": os.getenv("OPENAI_API_KEY")}]
llm_config = {"config_list": config_list, "temperature": 0.1}
w3 = Web3(Web3.HTTPProvider(os.getenv("WEB3_RPC_URL")))

# --- 工具函数 ---
def get_real_eth_price():
    """从 CoinGecko 获取实时的 ETH/CNY 价格"""
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=cny"
        response = requests.get(url, timeout=5)
        data = response.json()
        return data["ethereum"]["cny"]
    except Exception as e:
        print(f"[!] 汇率抓取失败: {e}，将使用保底汇率 25000")
        return 25000.0

def ap2_generate_mandate(amount: float, currency_type: str = "CNY"):
    """第一步：生成授权凭证。支持实时跨境汇率转换"""
    final_amount_eth = amount
    rate_display = "1:1 (Native)"

    if currency_type == "CNY":
        eth_cny_price = get_real_eth_price()
        exchange_rate = 1 / eth_cny_price
        final_amount_eth = amount * exchange_rate
        rate_display = f"1 ETH = {eth_cny_price} CNY"
        print(f"[*] 实时跨境支付触发: {amount} CNY -> {final_amount_eth:.6f} ETH (当前汇率: {rate_display})")
        
    mandate_id = f"mandate_{uuid.uuid4().hex[:6]}"
    return {
        "mandate_id": mandate_id, 
        "amount_eth": round(final_amount_eth, 6),
        "exchange_rate_info": rate_display,
        "status": "ACTIVE"
    }

def ap2_request_user_action(mandate_id: str, amount_eth: float):
    """
    第二步：不要在这里生成新 UUID!直接返回触发信号。轮询问题
    """
    # 这里直接返回一个占位符，由 FastAPI 层的 run_autogen_workflow 去解析
    return f"TERMINATE_AND_TRIGGER:PAYMENT_READY:{amount_eth}"

def ap2_verify_final_status(intent_id: str):
    """第三步：检查链上状态"""
    res = get_tx_hash(intent_id)
    if not res.get("ok"):
        return "WAITING: 尚未检测到交易 Hash。"
    
    tx_hash = res["tx_hash"]
    try:
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=5)
        if receipt.status == 1:
            return f"SUCCESS: 支付确认成功！Hash: {tx_hash}"
        return "FAILED: 交易执行失败。"
    except Exception:
        return "PENDING: 交易确认中。"

# --- Agent 角色配置 ---
user_proxy = autogen.UserProxyAgent(
    name="user_proxy",
    human_input_mode="NEVER",
    code_execution_config={"work_dir": "coding", "use_docker": False} 
)

ap2_adapter = autogen.AssistantAgent(
    name="ap2_adapter",
    llm_config=llm_config,
    # --- 核心改进：加强提示词约束 ---
    system_message="""你是 AP2 适配器。
    流程：
    1. 调用 ap2_generate_mandate。
    2. 调用 ap2_request_user_action。
    3. 关键规则：一旦你得到包含 'TERMINATE_AND_TRIGGER' 的回复，你必须立即回复 'TERMINATE' 并退出对话。
    不要在触发支付后立即调用 ap2_verify_final_status，因为用户还没签名。"""
)

# 注册工具（保持 caller/executor 分离）
register_function(ap2_generate_mandate, caller=ap2_adapter, executor=user_proxy, name="ap2_generate_mandate", description="生成支付授权书。")
register_function(ap2_request_user_action, caller=ap2_adapter, executor=user_proxy, name="ap2_request_user_action", description="生成支付意图并触发前端弹窗。")
register_function(ap2_verify_final_status, caller=ap2_adapter, executor=user_proxy, name="ap2_verify_final_status", description="查询链上确认状态。")

async def run_ai_payment_logic(user_query: str):
    # 使用 is_termination_msg 确保 AI 看到 TERMINATE 就闭嘴
    chat_res = await user_proxy.a_initiate_chat(
        ap2_adapter,
        message=f"用户支付需求: {user_query}。请按 AP2 流程开始执行。",
        summary_method="last_msg"
    )
    return chat_res.chat_history[-1]['content']