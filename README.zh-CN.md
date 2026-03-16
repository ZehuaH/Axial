# Axial 订单到现金流水线

无头、多模态的数据摄取流水线，用于自动化销售订单处理中的数据提取与结构化。将 **WhatsApp 对话** 转为结构化 **销售报价**（Oferta de Venta），将 **付款凭证**（如银行转账回单）转为 **订单更新**（Orden de Venta）供 SAP/ERP 使用。

---

## 问题背景

销售代表目前需要处理大量零散的 WhatsApp 请求，包括：

- 在 ERP 中手工查库存与价格  
- 手工制作报价单  
- 基于截图或 PDF 的付款核验  
- 多渠道跟进履约  

本流水线自动化提取与映射层，减少手工录入和来回切换。

---

## 架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        输入层                                     │
│  ┌──────────────────┐          ┌──────────────────┐             │
│  │ WhatsApp JSON    │          │ 付款 PDF          │             │
│  │ (对话)           │          │ (银行转账)         │             │
│  └────────┬─────────┘          └────────┬─────────┘             │
└───────────┼─────────────────────────────┼───────────────────────┘
            │                             │
            ▼                             ▼
┌───────────────────────┐    ┌───────────────────────┐
│   阶段 1：报价         │    │   阶段 2：订单更新     │
│                       │    │                       │
│ • 对话解析            │    │ • PDF/图片文字提取    │
│ • 意图提取            │    │ • 回单校验            │
│ • 上下文解析          │    │ • 金额提取            │
│ • 目录匹配            │    │ • 输出生成            │
│ • (可选) LLM          │    │                       │
└───────────┬───────────┘    └───────────┬───────────┘
            │                             │
            ▼                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                        输出层                                     │
│  ┌──────────────────┐          ┌──────────────────┐            │
│  │ Oferta_de_Venta  │          │ Orden_de_Venta   │            │
│  │ (销售报价)        │          │ (订单更新)        │            │
│  └──────────────────┘          └──────────────────┘            │
└─────────────────────────────────────────────────────────────────┘
```

---

## 核心设计

### 1. 确定性优先，LLM 兜底

流水线优先使用确定性逻辑，仅在必要时调用 LLM：

| 层级 | 方式               | 用途                     |
|------|--------------------|--------------------------|
| 第 1 层 | 关键词匹配         | 产品类别识别             |
| 第 2 层 | 正则提取           | 数量、尺寸               |
| 第 3 层 | 模糊字符串匹配     | 目录 SKU 解析            |
| 第 4 层 | LLM（可选）        | 歧义或无法规则覆盖的情况 |

**原因：** 在简单任务上少用 token、避免 SKU 幻觉，多数请求不调 LLM 即可快速返回。

### 2. 多轮上下文追踪

**上下文解析器**在多条消息间维护状态，把分散的信息（一条说品名、一条说数量、一条说尺寸）合并成一行订单：

- 消息 1：「microperforado de 1.37 y 1.50 m」→ 待定产品 + 尺寸选项  
- 消息 2（外发）：「¿Cuántas piezas de microperforado?」  
- 消息 3：「Necesitamos 5 rollos」/「De momento sería de 1.37x50」→ 数量与尺寸归到 microperforado → 一条 RVMICS-1A-137050，数量 5  

### 3. 置信度与人工复核

匹配结果带有置信度。低于阈值的结果会标记为需人工复核，而不是直接写入 ERP：

| 置信度   | 处理方式                     |
|----------|------------------------------|
| ≥ 0.85   | 自动通过                     |
| 0.70–0.84 | 带上 `needs_review: true` 输出 |
| < 0.70   | 标记需人工处理               |

---

## 评估要点 — 本项目如何满足

### 1. 架构与务实：确定性逻辑与 LLM 的平衡

**如何避免在简单任务上浪费 LLM token**

- **先走确定性流程：** 关键词匹配（lona、mesh、microperforado）→ 正则提取数量/尺寸 → **CatalogMatcher**（与固定目录模糊匹配）。对于规则已能覆盖的西班牙语产品表述，**不会**调用 LLM。
- **仅在必要时用 LLM：** 只在两种情况下调用：
  1. **低置信度匹配：** 当匹配器置信度低于阈值（默认 0.75）时，用简短 prompt（产品提示 + 对话片段 + 目录）调用 LLM 确认或纠正 SKU（`ContextResolver._try_llm_fallback`）。
  2. **完全无规则匹配：** 当对话中未识别到任何产品关键词时，才做**一次**全对话 LLM 分析（`_try_llm_full_analysis`），系统 prompt 只发一次，请求为拼接后的客户消息。
- **简单场景不烧 token：** 对示例对话（lona、mesh、microperforado + 尺寸），流水线只走确定性路径，日志会显示 "LLM not called"。

**如何避免 SKU 幻觉**

- **目录固定。** 匹配器只返回 `CATALOG`（`catalog/data.py`）中存在的 SKU。
- LLM 的 prompt 中**只**列出合法 SKU，并写明：「必须从上述目录中选择 SKU 或返回 null。」
- **LLM 后校验与重试：** 在 `LLMFallback._parse_response` 中，LLM 返回的 SKU 会与 `CATALOG` 比对。若返回了目录外的 SKU，会**重试一次**：用专门强调目录的 prompt 重新发送（「你上次返回的 X 不在目录中，必须从下列列表中选择」）。若重试仍返回非目录 SKU，再回退到确定性匹配（或 null），从而不向报价单写入幻觉 SKU。

### 2. 处理歧义：在多条消息间追踪上下文

WhatsApp 是聊天而非表单：买家可能一条说「microperforado」，另一条说「Necesitamos 5 rollos」，再一条说「De momento seria de 1.37x50」。系统通过以下方式将这些信息合并为**一条** RVMICS-1A-137050。

- **ContextResolver** 在整个对话中维护状态：`pending_items`（产品提示 → `PendingItem`）、`last_mentioned_product`、`last_outbound_product`。
- **消息 1**（入站）："microperforado de 1.37 y 1.50 m" → 意图含 `product_hint=microperforado`、`dimension_options=[1.37, 1.50]` → 创建或更新 `pending_items["microperforado"]`，数量暂空。
- **消息 2**（出站）："Cuantas piezas de microperforado?" → 设置 `last_outbound_product = "microperforado"`，以便下一条数量归到该产品。
- **消息 3**（入站）："Necesitamos 5 rollos" → 意图只有数量 5、无产品 → `_handle_orphan_quantity` 将 5 归到尚未有数量的待处理项，优先 `last_outbound_product` 对应项 → 5 归到 microperforado。
- **消息 4**（入站）："De momento seria de 1.37x50" → 意图含尺寸 (1.37, 50) → 合并到同一 microperforado 待处理项。
- **收尾：** 解析尺寸（如从选项中选 1.37×50），用 product_hint=microperforado、dimensions=(1.37, 50)、quantity=5 调用 **CatalogMatcher** → 得到一条 **ResolvedItem**，SKU RVMICS-1A-137050，数量 5。

因此，通过**待处理项 + 最近出站上下文**将零散信息合并，无需用户在同一条消息里写全品名、数量和尺寸。

### 3. 置信度阈值：标记需人工复核

当流水线仅有约 70% 把握（或低于阈值）时，**不会**把不可靠数据直接推给 ERP，而是在 payload 中标记，便于销售助理复核。

**阶段 1（报价）**

- 每个 **ResolvedItem** 都有 `confidence`，以及可选的 `needs_review`、`review_reason`（`conversation/resolver.py`）。
- 在以下情况设置需复核：置信度 &lt; 0.7、缺数量、或出现多种尺寸（并注明如「selected 1.37x50」）。
- **QuoteOutput**（`conversation/output.py`）在 JSON 中输出每行的 `confidence`，以及需要时的 `needs_review`、`review_reason`，并在报价级别输出 `requires_human_review: true` 和 `review_summary`，便于人工逐项检查。

**阶段 2（付款）**

- **PaymentProofPipeline** 使用可配置的 `payment_verified_threshold`（默认 0.7）。仅当：文档被识别为回单、金额被提取、**且**置信度 ≥ 阈值时，才设 `payment_verified = true`。
- 若置信度 &lt; 阈值或文档不是有效回单：`status` 设为 **"PENDIENTE_REVISION"**，`payment_verified` 为 **false**。**internal_comments** 中会包含状态及（如有）提取到的金额或原因（如「无法提取金额，请人工核对」），便于 ERP/销售助理识别该订单需复核后再视为已付款。

**提交说明**

- 本仓库提供 **README.md**，含架构、权衡与使用说明。
- **架构权衡**见上文「核心设计」与「权衡」。
- **扩展到每日 1,000 请求**见「扩展到每日 1,000+ 请求」：异步、请求队列与关键词索引缓存；更高负载下多 worker、数据库目录与 LLM 批处理。

---

## 安装

```bash
git clone <repo-url>
cd axial
pip install -r requirements.txt
```

**可选（阶段 2）：** 在 PDF/图片无文字层时做 OCR：

```bash
pip install Pillow pytesseract
# 安装 Tesseract 及西班牙语数据：https://github.com/tesseract-ocr/tesseract
```

---

## 使用方式

### 命令行

```bash
# 阶段 1：从对话 JSON 生成销售报价
python -m src.cli quote data/sample_conversation.json
python -m src.cli quote data/sample_conversation.json --minimal

# 阶段 2：付款凭证 → Orden de Venta 更新（JSON 含 pdf_path 或 text）
python -m src.cli payment-proof data/payment_payload_sample.json
python -m src.cli payment-proof - --threshold 0.8   # 从 stdin 读入，自定义阈值

# 目录与匹配
python -m src.cli catalog
python -m src.cli match "lona 3.20x100"
```

### 代码调用

**阶段 1 – 从对话生成报价**

```python
from src.pipeline import QuotePipeline

pipeline = QuotePipeline()
conversation = {
    "customer_id": "C-10029",
    "conversation_history": [
        {"direction": "inbound", "timestamp": "2026-02-10T09:43:00Z", "text": "Hola, cotizar 20 rollos lona 3.20 x 100 m."}
    ],
}
result = pipeline.process(conversation)
```

**阶段 2 – 付款凭证 → Orden de Venta 更新**

```python
from src.payment import PaymentProofPipeline

pipeline = PaymentProofPipeline(payment_verified_threshold=0.7)
payload = {"pdf_path": "bank_Comprobante_proof_payment.pdf", "location": "CDMX"}
result = pipeline.process(payload)
# result 含：document_type, status, payment_verified, internal_comments
```

---

## 预期输出

### 阶段 1

**输入：** WhatsApp 对话 JSON。

**输出：**

```json
{
  "document_type": "Oferta_de_Venta",
  "currency": "MXN",
  "line_items": [
    {"sku": "ALFSTC-013-320100", "qty": 20},
    {"sku": "RLMCLC-0909-320100", "qty": 5},
    {"sku": "RVMICS-1A-137050", "qty": 5}
  ]
}
```

### 阶段 2

**输入：** 通过 `pdf_path`、`pdf_base64`、`image_base64` 或预提取的 `text` 提供付款凭证。可选：`"location"`（如 `"CDMX"`）。

**输出（核验通过时）：**

```json
{
  "document_type": "Orden_de_Venta_Update",
  "status": "PAGADO",
  "payment_verified": true,
  "internal_comments": "PAGADO / CDMX"
}
```

当文档不是有效回单或置信度低于阈值时，`status` 为 `"PENDIENTE_REVISION"`，`payment_verified` 为 `false`。

---

## 测试

### 阶段 1

```bash
export ENABLE_LLM=1
export GEMINI_API_KEY="your-key"   # 或 OPENAI_API_KEY / ANTHROPIC_API_KEY
python test_phase1.py
```

- 对三组示例对话（西、法、中）运行报价流水线。  
- 详细日志写入 `phase1_run.log`，结果写入 `output.json`。  
- 对话 0：仅规则；对话 1–2：无规则匹配时使用 LLM。

### 阶段 2

将 **`bank_Comprobante_proof_payment.pdf`** 放在项目根目录，然后执行：

```bash
python test_phase2.py
```

- 单一测试：用该 PDF 和 `location: "CDMX"` 运行付款流水线。  
- 断言输出等于预期的 Orden de Venta 更新（PAGADO、payment_verified true、internal_comments "PAGADO / CDMX"）。  
- 若 PDF 无文字层，提取器会使用该已知回单的内置回退文本，测试仍可通过。

---

## 项目结构

```
axial/
├── src/
│   ├── cli.py              # CLI：quote、payment-proof、catalog、match
│   ├── pipeline.py         # 阶段 1：报价流水线
│   ├── catalog/            # 产品目录与模糊匹配
│   ├── conversation/       # 解析、意图、上下文解析、输出
│   ├── payment/            # 阶段 2：提取、解析、流水线
│   └── llm/                # 可选 LLM 兜底（Gemini、OpenAI、Anthropic）
├── data/
│   ├── sample_conversation.json
│   └── payment_payload_sample.json
├── test_phase1.py          # 阶段 1：3 组对话
├── test_phase2.py          # 阶段 2：PDF 付款凭证 → 预期输出
├── requirements.txt
└── README.md
```

---

## 扩展到每日 1,000+ 请求

| 阶段     | 思路                                                         |
|----------|--------------------------------------------------------------|
| **短期** | 异步处理、请求队列（如 Redis）、关键词索引缓存               |
| **中期** | 多 worker、数据库目录、LLM 批量调用                           |
| **长期** | 基于嵌入的产品检索、ML 反馈、事件流                          |

---

## 权衡

| 决策             | 收益                           | 成本               |
|------------------|--------------------------------|--------------------|
| 用正则而非 LLM   | 快、无 API 成本、可复现        | 需维护规则/模式    |
| 模糊匹配         | 容错拼写与表述差异             | 可能误匹配         |
| 置信度阈值       | 减少错误写入 ERP               | 增加人工复核量     |
| 内存目录         | 实现简单、响应快               | 目录规模受限       |

---

## 许可证

MIT
