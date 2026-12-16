# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Phan Hoàng Phúc · **MSSV:** 2A202603455 · **Lớp:** L3A · **Provider / model:** `LLM_PROVIDER=openai` (endpoint OpenAI-compatible của DeepSeek, `OPENAI_BASE_URL=https://api.deepseek.com`), `MODEL_STRONG=deepseek-chat`, `MODEL_FAST=deepseek-chat`. Không dùng embedding (BM25 thuần). Giá đặt trong `.env`: 0,28 / 0,42 USD mỗi 1M token vào / ra cho cả hai tầng.

## 0. Đọc repo (mục 0.1)

1. **Công bằng:** mọi hệ thống đều gọi `llm.chat()` với cùng client, cùng `MODEL_STRONG`, cùng `generate()` + `ANSWER_SYSTEM` và cùng `max_tokens`; chỉ *ngữ cảnh* khác nhau. Cache trả lại cả latency gốc nên chạy lại vẫn so được. **Token song song:** `llm.imap()` cho mỗi thread một `Usage` riêng (thread-local), khi xong thì `_merge()` cộng vào `Usage` của thread gọi (có `_lock`); benchmark `reset_usage()` trước/sau mỗi câu và loại token của judge.
2. **Metadata trang:** front-matter `url, title, section, prev, next, links, symbols` + thân markdown. `next` → cạnh `NEXT` (Part 5) và mục "(next page)" của `follow_links` (Part 3); `links` → `LINKS_TO` và tool `follow_links`; `symbols` → node `Symbol`, cạnh `MENTIONS`/`MEMBER_OF` (Part 5), seed của GraphRAG (Part 6).
3. **Loại câu:** single_hop 13, multi_hop 4, cross_component 3, aggregation 2, conflict 1, unanswerable 2. Tôi đoán flat sẽ thua ở multi_hop/cross_component (cần ≥ 2 trang) và conflict (top-k dễ chỉ lấy một phía). Đối chiếu ở mục 7: đoán sai, flat không thua nhóm nào trên corpus này.

## 1. Khám phá corpus

| Section | timeline-js | timeline-react | examples | features | installing | basics | best-practices | integrations | about | graph-nexus | site |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Số trang | 24 | 21 | 13 | 12 | 10 | 8 | 7 | 6 | 5 | 3 | 1 |

Dài nhất: `graph-nexus-timeline-js-api` 41 246 ký tự (rồi `timeline-react-api` 34 757, `graph-nexus-api` 19 027); ngắn nhất: `examples-teammessages` 105 ký tự. Tổng 443 612 ký tự. **17 cặp gần trùng** (Jaccard shingle 5 từ ≥ 0,5): 16 cặp `timeline-js-*` ↔ `timeline-react-*` khác section (cao nhất `handling-time` 0,98) + 1 cặp cùng section `using-…-with-react` ↔ `with-vue` (0,57). **Top symbol:** `Chart.load` 12 trang, `Chart.layout` 10, `Chart.foreground` 8, `Chart.options`/`expand`/`setProperties`/`merge`, `Graph.neighbours` 6; 266 symbol khác nhau; 76/110 trang không có symbol nào.

Nhận xét: gần một nửa corpus (45 trang Timeline) là hai bản gần như y hệt nên top-k chunk dễ bị chiếm bởi bản sao; thông tin một câu trả lời thường rải ở 2–3 trang (q11 cần 3 trang, q23 cần 3); và có mâu thuẫn thật (PDF export: "None" ở trang PDF Export vs "requires PDFKit" ở Security/Third-party). Ba trang API dài 19–41 nghìn ký tự làm chunk theo cửa sổ cố định bị cắt ngang mục.

## 2. Chunking, BM25, flat RAG

`fixed` 499 chunk, `heading` 808 chunk. Đo trên 23 câu có gold (BM25, top-6 chunk):

| Câu hỏi | Gold page | `fixed` top-6 có gold? (hạng gold đầu) | `heading` top-6 có gold? (hạng) |
|---|---|---|---|
| q09 | basics-map-mode, basics-combos | 1/2 (hạng 2) | 1/2 (hạng 1) |
| q10 | features-3d-view, basics-map-mode | 1/2 (hạng 3) | 1/2 (hạng 1) |
| q11 | pdf-export, about-security, third-party-libraries | 2/3 (pdf-export **không** vào) | 3/3 (pdf-export hạng 6) |
| q13 | timeline-js-migration | có (hạng 2) | có (hạng 1) |
| q17 | aggregate-links, alpha-beta-features | 2/2 (hạng 3) | 2/2 (hạng 2) |
| q18 | deprecation-process, installing-upgrading | 1/2 (hạng 2) | 1/2 (hạng 3) |
| **23 câu** | | recall 92,0 %, đủ gold 19/23, hạng TB 1,87 | recall 93,5 %, đủ gold 20/23, hạng TB 1,65 |

**Breadcrumb:** bỏ breadcrumb khỏi `heading` thì recall giữ 93,5 % nhưng hạng trung bình của gold tụt 1,65 → 1,83: tiêu đề trang/mục ("PDF Export > Dependencies") thêm đúng các từ khoá câu hỏi hay dùng vào mọi chunk của mục đó, kể cả chunk chỉ có code. **Tokenizer:** tách `camelCase`/`dotted` giúp câu hỏi gõ tên API (`webGLSupport`) khớp cả `webgl support`. Trên 23 câu này tokenizer thường (không tách) lại cho recall 95,7 % (21/23), vì phần lớn câu hỏi viết bằng ngôn ngữ tự nhiên chứ không gõ tên API; lợi ích của tokenizer tách chỉ thấy rõ với truy vấn chứa symbol.

## 3. Agentic loop

| Câu | Số bước | Chuỗi hành động | Dừng vì |
|---|---|---|---|
| q01 (WebGL support) | 1 | search ban đầu → judge `answer` | đủ ngữ cảnh |
| "Which pages does the WebGL integration page link to, and what does the linked performance page recommend?" (câu tự đặt) | 3 | `follow_links(integrations-webgl)` → `open_page(about-performance)` → `answer` | đủ ngữ cảnh |
| q24 (giá licence) | 4 | `search` ×4 (license pricing / cost / agreement terms / …) | lượt 4 không thêm bằng chứng mới → kẹt; trả lời "The documentation does not cover this." (q25: 3 bước, 2 search rồi từ chối) |

Trên 25 câu: 22 câu dừng ngay bước 1, chỉ q07 (3 bước, có `open_page` trang centrality), q24, q25 đi tiếp; không câu benchmark nào cần `follow_links`, nên tôi phải tự đặt câu để có trace đó. **Chi phí:** agentic trung bình 2,28 lời gọi/câu (flat 1,0), 2 135 token vào (flat 1 023, gấp 2,1×), 0,00065 USD/câu (flat 0,00033), latency 1,88 s (flat 0,91 s). Judge (deepseek-chat ở tầng fast) dễ dãi: ở q11 nó coi top-4 ban đầu là "đủ" nên câu trả lời chỉ chọn một phía (0,5); ở q13 nó cũng dừng sớm (0,5).

## 4. Compiled wiki

- 110 lời gọi ghi chú + 22 lời gọi biên dịch; 16 trang bị đánh dấu bản sao (tất cả `timeline-react-*` → `timeline-js-*`). Dòng CONFLICT về PDF (trích `_lint.md`, mục `dependencies-security`): *CONFLICT: "PDF export requires no extra dependencies because the PDF writer is built into Nexus" [graph-nexus-features-pdf-export] vs "PDF chart export requires importing PDFKit and optionally SVG-to-PDFKit as third-party plugins" [graph-nexus-about-security] …*. **Kiểm tra trang gốc:** `pdf-export.md` mục "## Dependencies": "None. The PDF writer is built into Nexus…"; `about-security.md`: "Using PDF chart export requires importing PDFKit and optionally SVG-to-PDFKit as third-party plugins."; `third-party-libraries.md`: "PDF export uses PDFKit and can also use SVG-to-PDFKit."; `installing-upgrading.md` có bảng `pdfkit.standalone.js … Required for PDF export`. Mâu thuẫn là thật.
- Wiki sinh 55 dòng có chữ CONFLICT trong 19 trang, nhưng nhiều dòng là "lưu ý" chứ không phải mâu thuẫn: trong 9 dòng liên quan export/dependency tôi đọc, 3 dòng đúng (đều cùng gốc "no runtime dependency" vs "PDFKit/Leaflet"), 6 dòng là chú thích khác phạm vi (vd. "no dependency" vs "ảnh cross-origin cần CORS").
- Chi phí index wiki (`out/index_costs.json`): **132 lời gọi, 201 876 token vào / 81 305 token ra, 349,5 s LLM, 0,0907 USD.**

## 5. Knowledge graph

| Lớp | Node | Cạnh |
|---|---|---|
| (a) deterministic | Page 110, Section 11, Symbol 266, Object 11 | MENTIONS 434, LINKS_TO 347, MEMBER_OF 256, IN_SECTION 110, NEXT 95 (= 1 242) |
| (b) llm | Feature 198, Option 159, Value 106, Component 76, Method 67, Library 52, Event 33, Mode 33 | REQUIRES 255, PART_OF 209, CONFIGURED_BY 207, DEFAULT_IS 105, ALTERNATIVE_TO 74, IGNORES 42, INCOMPATIBLE_WITH 39, REPLACED_BY 23 (= 954) |
| (c) derived | – | MENTIONED_IN 1 297, RELATED 778 (= 2 075) |
| Tổng | 1 122 | 4 271 (bản `--no-llm`: 398 node / 1 398 cạnh, RELATED 156) |

- Triple thô 966: giữ 954 (98,8 %), loại vì sai ontology 5 (0,5 %), sai evidence 7 (0,7 %). Chi phí: 110 lời gọi, 120 676 / 59 800 token, 0,0589 USD.
- 3 triple hữu ích: `view3d -[INCOMPATIBLE_WITH]-> map mode` [3d-view] "Map mode is always 2D: view3d is ignored while a map is shown" (trả lời thẳng q10); `PDF chart export -[REQUIRES]-> PDFKit` [about-security] (một phía của q11); `degrees -[IGNORES]-> self links` [self-links] (q06).
- Triple sai lọt lưới: `Time Bar -[INCOMPATIBLE_WITH]-> map mode` với evidence "the time bar works with a chart in map mode", nghĩa ngược hẳn. Lọt vì `evidence_ok` chỉ kiểm câu trích **có trong trang**, không kiểm câu trích **có ủng hộ quan hệ** hay không. Tương tự `Nexus -[REQUIRES]-> WebGL` kèm câu "The only features requiring third-party plugins are optional to use."

## 6. GraphRAG

- **q11:** seed = `ent:pdf export`, `ent:nexus` + 3 trang BM25 (third-party-libraries, about-security, basics-architecture). Mở rộng 2 bước: 200 node / 420 cạnh, chạm 53 trang. 6 trang đưa vào ngữ cảnh: pdf-export, chart-export, using-…-plain-javascript, about-security, third-party-libraries, basics-architecture, đủ 3 trang gold. Top-6 của flat (third-party-libraries, about-security, basics-architecture, graph-nexus, chart-export, pdf-export) cũng đủ 3 gold. Dù vậy cả graph lẫn flat đều trả lời "Yes, PDFKit" mà không nêu mâu thuẫn: facts PDFKit (lớp llm, điểm cao) chiếm đầu ngữ cảnh, còn đoạn "Dependencies: None" của pdf-export không phải chunk BM25 tốt nhất của trang đó. Chỉ wiki nêu được mâu thuẫn vì nó đã được tính sẵn lúc biên dịch.
- Bản đầu tôi xếp trang hoà điểm theo thứ tự chữ cái, nên `third-party-libraries` (gold) bị đẩy ra ngoài top-6 nhường cho `about-accessibility`. Tôi đổi sang xếp hoà bằng điểm BM25 của chunk tốt nhất trong trang (commit riêng).
- **Bỏ hub cut-off** (`HUB_DEGREE` = ∞): subgraph q11 tăng 200 → 349 node, 420 → 944 cạnh; top-6 trang và câu trả lời không đổi, chỉ tốn thời gian duyệt. 42 node có bậc > 40 (lớn nhất `page:graph-nexus-api-signatures` 201, `basics-map-mode` 126, `basics-combos` 124). Hub nguy hiểm nhất lại là seed chung chung như `ent:nexus` (seed luôn được mở rộng): ở q20 nó kéo vào facts của các trang cài đặt khác, đẩy `installing-upgrading` (gold) ra khỏi top-6 nên graph trả lời "not covered" (0 điểm); hybrid lấy lại trang đó nhờ chunk BM25 (1 điểm).

## 7. Benchmark

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 26% | 0% | 1.24 | 1.0 | 45 / 79 | 0.0000 | 0 |
| flat | 98% | 93% | 0.91 | 1.0 | 1023 / 96 | 0.0003 | 0 |
| agentic | 94% | 92% | 1.88 | 2.3 | 2135 / 132 | 0.0007 | 0 |
| wiki | 86% | 98% | 0.95 | 1.0 | 3485 / 93 | 0.0010 | 0 |
| graph | 90% | 83% | 0.92 | 1.0 | 2899 / 80 | 0.0008 | 0 |
| hybrid | 92% | 98% | 0.98 | 1.0 | 3076 / 82 | 0.0009 | 0 |

Theo loại (flat / agentic / wiki / graph / hybrid): single_hop 100/96/88/88/92; multi_hop 100/88/88/100/100; cross_component 100/100/67/100/100; aggregation 75/100/75/75/75; conflict 100/50/100/50/50; unanswerable 100 cả năm (closed_book 50).

1. **Thắng theo loại:** flat thắng hoặc hoà mọi loại trừ aggregation. Agentic thắng aggregation nhờ q07: nó `open_page` trang centrality và thấy cả betweenness lẫn PageRank dùng hướng (flat chỉ thấy PageRank, 0,5). Wiki thua cross_component ở q09: bài wiki `map-mode` đã nén mất chi tiết "combo bị đóng khi sang map mode", nên dù recall = 1 nó vẫn trả lời "not covered" (0). Graph thua single_hop ở q20 (xem mục 6). Conflict chỉ có 1 câu (q11), wiki là hệ duy nhất thật sự nêu mâu thuẫn.
2. **Recall và accuracy:** recall giải thích khoảng cách closed_book (0 % → 26 %) với các hệ còn lại, nhưng không giải thích thứ hạng giữa các hệ có retrieval: wiki recall 98 % mà accuracy chỉ 86 % (recall của wiki đo slug được *trích dẫn* trong bài wiki, không đo văn bản gốc). Có 6 câu wiki recall = 1 mà vẫn < 1 điểm (q04, q07, q09, q18, q19, q22); graph/hybrid có q11, q19 recall = 1 mà 0,5. Ngược lại flat recall < 1 ở q09, q10, q18 vẫn đúng vì một trang gold đã đủ.
3. **Hoà vốn:** N* = chi phí index / (chi phí mỗi câu của flat − chi phí mỗi câu của X). Wiki 0,0907 USD index nhưng mỗi câu 0,00102 USD > flat 0,00033 USD (3 485 vs 1 023 token vào); graph 0,0589 USD index, mỗi câu 0,00085 USD > flat. Mẫu số âm nên **không bao giờ hoà vốn** về token, kể cả so với agentic (0,00065). Wiki chỉ "đáng tiền" nếu giá trị của việc nêu đúng mâu thuẫn (q11) lớn hơn ~0,09 USD index cộng ~0,0007 USD/câu.
4. **Kiểm tra tay** (10 ô, chọn những ô tôi nghi ngờ nên lệch về phía bất đồng): đồng ý **7/10** (graph q20 = 0, wiki q09 = 0, hybrid q03 = 0,5, flat q07 = 0,5, agentic q13 = 0,5, graph q19 = 0,5, wiki q11 = 1). 3 ô không đồng ý, cả ba judge chấm **cao hơn** tôi: flat q11 = 1 (câu trả lời chỉ nói PDFKit, không nêu mâu thuẫn, theo rubric phải 0,5); closed_book q14 = 1 (đoán đúng "No" nhưng bịa chi tiết "new timeline data model"; tôi cho 0,5); agentic q07 = 1 (thêm khẳng định sai "Degree, Closeness cũng dùng hướng"; tôi cho 0,5). Nếu sửa theo tay, flat còn 96 %, conflict của flat còn 50 %. Thiên lệch có thể có: judge cùng model với generator nên dễ ưu ái cách diễn đạt của chính nó (Panickssery et al. 2024) và dễ chấm câu dài, có nhiều trích dẫn là "đầy đủ" (Zheng et al. 2023).
5. **Bootstrap 1 000 lần (seed 17), hiệu accuracy, CI 95 %:** flat − closed_book +72 điểm [+58; +86]; flat − wiki +12 [+2; +22] (có ý nghĩa); flat − graph +8 [0; +18]; flat − hybrid +6 [0; +14] (sát biên 0); flat − agentic +4 [−2; +12] và hybrid − graph +2 [−6; +12] (chứa 0, chưa đủ bằng chứng). Với 25 câu, chênh dưới ~10 điểm phần trăm chưa phân biệt được.

**Bonus.** *Graph thắng có lý do:* không đạt. Trên nhóm multi_hop + cross_component + conflict (8 câu) graph = hybrid = 93,8 % < flat 100 %. *Global summaries* (`kb/global_search.py`): Louvain (networkx, seed 17) trên phép chiếu vô hướng các cạnh ngữ nghĩa → 18 cộng đồng ≥ 4 node (lớn nhất 225 node), 18 lời gọi tóm tắt (26 788 / 11 499 token, 0,0123 USD). Hỏi: chọn 6 bản tóm tắt theo BM25 rồi `generate()`. Trên 2 câu aggregation: global 50 % (q07 = 1, q21 = 0) vs flat/graph/hybrid 75 %. q07 cải thiện vì tóm tắt cộng đồng centrality gom đủ ba độ đo có hướng; q21 thất bại vì bản tóm tắt cộng đồng WebGL đã bỏ danh sách 17 ngôn ngữ, đúng điểm yếu "nén làm mất liệt kê". Trên 10 câu không phải single_hop, global chỉ đạt 40 %. *LazyGraphRAG:* chạy graph/hybrid trên đồ thị `--no-llm`: graph 76 %, hybrid 82 % (so với 90 % / 92 %). Lớp LLM đáng +14 / +10 điểm với 110 lời gọi, 0,059 USD. *SIMILAR_TO:* 124 cặp (117 là Symbol); tôi tự gán 20 cặp mẫu, chỉ 5 đúng (~25 %, vd. `heatmapPadding ~ heatmapThreshold` đúng, `Chart.each ~ Chart.hide` sai do cùng nằm trên trang liệt kê API), nên tôi không đưa vào GraphRAG.

**Giới hạn:** 25 câu (conflict n = 1, aggregation n = 2), mỗi hệ chạy một lần, judge trùng model generator, `MODEL_FAST` = `MODEL_STRONG` nên agentic không được hưởng lợi từ model rẻ. Giá 0,28 / 0,42 USD là bảng giá công bố của DeepSeek tôi đặt tay, chưa đối chiếu hoá đơn. Không bật embedding. Dùng DeepSeek thay OpenAI vì máy không có OpenAI key hợp lệ.

## 8. Khuyến nghị

> *"Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn flat RAG (heading chunk + BM25) làm mặc định, cộng một bước wiki biên dịch chỉ để chạy lint mâu thuẫn định kỳ, vì…"*

Flat đạt 98 % (96 % sau khi tôi chấm lại tay) với chi phí rẻ nhất (0,00033 USD, 1 lời gọi, 0,91 s mỗi câu), và CI bootstrap cho thấy chưa hệ nào vượt nó. Wiki/graph tốn 0,06–0,09 USD index và đắt hơn mỗi câu nên không bao giờ hoà vốn về token. Giá trị thật của wiki là phát hiện mâu thuẫn trong tài liệu (q11), nên tôi dùng nó như công cụ kiểm tra chất lượng docs chứ không phải đường trả lời chính. Agentic chỉ đáng bật cho câu liệt kê/tổng hợp (q07) và cần judge khắt khe hơn. Graph cần sửa seed chung chung (`ent:nexus`) và kiểm tra evidence có ủng hộ quan hệ trước khi đáng tin hơn flat.

---
Công cụ hỗ trợ: có dùng trợ lý AI khi làm lab (đọc mã, gợi ý cài đặt, soạn nháp báo cáo); số liệu lấy từ lần chạy của tôi trong `out/`.
