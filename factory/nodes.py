"""Static definitions of the assembly line: item types and the human stations
(nodes) that produce them.

There is deliberately no logic here that *generates* content. A node only
declares: what it consumes (parent_types), what it emits (output_type), and the
shape of the form a human fills in. Everything inside the form is typed by a
human. That is the whole point of the empty factory.
"""

# ---------------------------------------------------------------------------
# Field specs. A field is (name, label, kind, required).
#   kind: "text" | "textarea" | "list"   ("list" = one item per line)
# ---------------------------------------------------------------------------

ITEM_TYPES = {
    "DownloadedPaper": {
        "label": "DownloadedPaper / DLした論文",
        "fields": [
            ("title", "Title / タイトル", "text", True),
            ("authors", "Authors / 著者", "text", False),
            ("year", "Year / 年", "text", False),
            ("source", "URL / DOI", "text", False),
            ("file_path", "File path / ファイルパス", "text", False),
            ("notes", "Notes / メモ", "textarea", False),
        ],
    },
    "StructuredPaper": {
        "label": "StructuredPaper / 加工済み論文",
        "fields": [
            ("summary", "Summary / 要旨（手で整形）", "textarea", True),
            ("key_claims", "Key claims / 主要な主張（1行1件）", "list", False),
            ("methods", "Methods / 手法", "textarea", False),
            ("relevance", "Relevance to my problem / 自分の問題との関係", "textarea", False),
        ],
    },
    "PosedQuestion": {
        "label": "PosedQuestion / 立てた問い",
        "fields": [
            ("question", "Question / 問い", "textarea", True),
            ("motivation", "Motivation / 動機", "textarea", False),
            ("scope", "Scope / 射程", "textarea", False),
        ],
    },
    "Prediction": {
        "label": "Prediction / 予想（提出で凍結）",
        "fields": [
            ("prediction", "Prediction / 予想する結果", "textarea", True),
            ("rationale", "Rationale / 根拠", "textarea", False),
            ("confidence", "Confidence / 確信度", "text", False),
            ("falsifier", "What would falsify this / 反証条件", "textarea", False),
        ],
    },
    "Plan": {
        "label": "Plan / 実行計画",
        "fields": [
            ("approach", "Approach / 方針", "textarea", True),
            ("units", "Execution units / 実行ユニット（1行1件）", "list", True),
            ("resources", "Resources / リソース・道具", "textarea", False),
        ],
    },
    "Result": {
        "label": "Result / 実行結果",
        "fields": [
            ("result", "Result / 結果", "textarea", True),
            ("observations", "Observations / 観察", "textarea", False),
            ("data_path", "Data / artifact path / データ・成果物パス", "text", False),
        ],
    },
    "VerifiedResult": {
        "label": "VerifiedResult / 検証済み結果（QC通過）",
        # Produced by the QC node; its content is filled from the QC verdict.
        "fields": [
            ("verdict_notes", "Verdict notes / 判定メモ", "textarea", False),
        ],
    },
    "PaperFragment": {
        "label": "PaperFragment / 論文断片",
        "fields": [
            ("section", "Section / 節", "text", False),
            ("text", "Fragment text / 本文断片", "textarea", True),
            ("claims_supported", "Claims supported / 支持する主張（1行1件）", "list", False),
        ],
    },
}

# ---------------------------------------------------------------------------
# Nodes (human stations). order is the canonical line; loops are allowed via
# parent_types (the return belt feeds Result/VerifiedResult back into 問い立て).
# ---------------------------------------------------------------------------

NODES = [
    {
        "key": "collect",
        "label": "収集 / Collect",
        "output_type": "DownloadedPaper",
        "parent_types": [],            # entry point
        "blurb": "論文をDLして登録する。中身の自動取得はしない。",
    },
    {
        "key": "process",
        "label": "加工 / Process",
        "output_type": "StructuredPaper",
        "parent_types": ["DownloadedPaper"],
        "blurb": "DLした論文を手で整形・構造化する。",
    },
    {
        "key": "pose",
        "label": "問い立て / Pose",
        "output_type": "PosedQuestion",
        # return belt: a Result / VerifiedResult can spawn a new question.
        "parent_types": ["StructuredPaper", "Result", "VerifiedResult"],
        "blurb": "問いを立てる。結果から新しい問いを立てると戻りベルトが閉じる。",
    },
    {
        "key": "predict",
        "label": "予想 / Predict",
        "output_type": "Prediction",
        "parent_types": ["PosedQuestion"],
        "locks": True,                 # frozen on submit
        "blurb": "結果を予想する。提出した瞬間に凍結され、以後編集不可。",
    },
    {
        "key": "plan",
        "label": "計画 / Plan",
        "output_type": "Plan",
        "parent_types": ["PosedQuestion", "Prediction"],
        "blurb": "実行計画を立てる。ユニットに分割する。",
    },
    {
        "key": "execute",
        "label": "実行 / Execute",
        "output_type": "Result",
        "parent_types": ["Plan", "Prediction"],
        "requires_locked_prediction": True,
        "blurb": "計画を実行し結果を記録する。凍結された予想が無いと実行できない。",
    },
    {
        "key": "qc",
        "label": "検証 / QC",
        "output_type": "VerifiedResult",   # only on PASS
        "parent_types": ["Result"],
        "is_qc": True,
        "blurb": "不良／発見を切り分け、通す・差し戻し・廃棄を選ぶ。",
    },
    {
        "key": "paper",
        "label": "論文断片 / Paper",
        "output_type": "PaperFragment",
        "parent_types": ["VerifiedResult", "Result"],
        "blurb": "検証済み結果から論文の断片を書く。",
    },
]

NODE_BY_KEY = {n["key"]: n for n in NODES}

SENDBACK_LIMIT = 3  # warn when a single Result is bounced more than this many times


def node_for_output(item_type):
    for n in NODES:
        if n["output_type"] == item_type:
            return n
    return None
