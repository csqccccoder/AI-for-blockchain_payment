import os
import uuid
import asyncio
from typing import Dict, Optional
from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
# 导入修改后的逻辑
from .main_B_v2 import run_ai_payment_logic, user_proxy, ap2_adapter
from .tx_bridge import set_tx_hash, get_tx_hash

app = FastAPI(title="AP2 Agentic Payment Bridge")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

db: Dict[str, dict] = {}

class IntentRequest(BaseModel):
    user_query: str
    wallet_address: str
    payee_address: str  # 新增：收款人
    fiat_type: str      # 新增：原始法币 (CNY/USD...)
    target_token: str   # 新增：目标数字币 (ETH/USDT...)

@app.post("/api/v1/intent")
async def create_intent(req: IntentRequest, background_tasks: BackgroundTasks):
    intent_id = f"pi_{uuid.uuid4().hex[:8]}"
    db[intent_id] = {
        "status": "AGENT_PLANNING",
        "query": req.user_query,
        "wallet": req.wallet_address,
        "payee_address": req.payee_address, # 存入用户指定的收款人
        "fiat_type": req.fiat_type,
        "target_token": req.target_token,
        "mandate": None
    }
    background_tasks.add_task(run_autogen_workflow, intent_id)
    return {"intent_id": intent_id}

@app.get("/api/v1/status/{intent_id}")
async def get_status(intent_id: str):
    if intent_id not in db:
        raise HTTPException(status_code=404, detail="Intent not found")
    return db[intent_id]

@app.post("/api/v1/broadcast")
async def submit_broadcast(intent_id: str, tx_hash: str, background_tasks: BackgroundTasks):
    if intent_id not in db:
        raise HTTPException(status_code=404, detail="Intent not found")
    db[intent_id]["tx_hash"] = tx_hash
    db[intent_id]["status"] = "ONCHAIN_PENDING"
    background_tasks.add_task(monitor_chain_receipt, intent_id, tx_hash)
    return {"ok": True}

# --- 核心修复：AutoGen 对接解析层 ---

async def run_autogen_workflow(intent_id: str):
    query = db[intent_id]["query"]
    print(f"[*] AI Agent 正在接入处理意图: {intent_id}")
    try:
        # 1. 运行 AI 对话
        await run_ai_payment_logic(query)

        # 2. 【终极修复逻辑】：通过 chat_messages 字典获取历史记录
        # 这是 AutoGen 存储历史的最底层方式，绝对不会报 AttributeError
        payment_signal = None
        
        # 获取 user_proxy 和 ap2_adapter 之间的所有对话
        # 注意：这里需要根据你定义的 agent 名字来取 key
        messages = user_proxy.chat_messages.get(ap2_adapter, [])
        
        # 从后往前找，找到那条包含支付指令的消息
        for msg in reversed(messages):
            content = msg.get("content", "")
            if "TERMINATE_AND_TRIGGER" in content:
                payment_signal = content
                break

        if payment_signal:
            # 解析格式: TERMINATE_AND_TRIGGER:PAYMENT_READY:0.001421
            parts = payment_signal.split(":")
            amount = parts[2] 
            
            # 更新数据库，触发前端弹窗
            db[intent_id]["status"] = "AWAITING_BROADCAST"
            db[intent_id]["mandate"] = {
                "amount": amount, 
                "payee": os.getenv("WEB3_PAYEE_ADDRESS") 
            }
            print(f"[OK] 状态已更新！Intent ID: {intent_id} | 金额: {amount} ETH")
        else:
            print("[!] 未在对话历史中搜寻到支付信号")

    except Exception as e:
        print(f"[!] 彻底报错了: {e}")
        db[intent_id]["status"] = "FAILED"

async def monitor_chain_receipt(intent_id: str, tx_hash: str):
    print(f"[*] Monitoring tx: {tx_hash}")
    # 模拟等待出块，实际项目中请调用 w3.eth.wait_for_transaction_receipt
    await asyncio.sleep(5) 
    db[intent_id]["status"] = "SUCCESS"
    print(f"[#] Transaction {tx_hash} confirmed!")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)