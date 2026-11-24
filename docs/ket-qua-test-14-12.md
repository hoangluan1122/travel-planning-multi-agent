# Kết quả kiểm thử TravelMate

Chạy ngày 14/12/2026 trên nhánh `main` (commit `1c92d74`), máy Windows, Python 3.12, SQLite.
Lệnh: `python -m pytest tests -q --junitxml=junit.xml`. Bảng được dựng tự động từ file `junit.xml`.

## 1. Tổng hợp

| | Máy dev (14/12) | CI trên GitHub Actions (main, `1c92d74`) |
|---|---:|---:|
| Số file test | 59 | 59 |
| Tổng số test | 940 | 940 |
| Đạt | 913 | 940 |
| Bỏ qua | 27 | 0 |
| Lỗi | 0 | 0 |
| Thời gian | 252 giây | 63 giây |
| Môi trường | SQLite | SQLite + PostgreSQL 17 + Chromium |

Lý do bỏ qua trên máy dev (CI có đủ nên chạy hết): thiếu PostgreSQL: 26 test, thiếu Node.js: 1 test.

## 2. Theo loại test

| Loại | Kiểm điều gì | Số file | Số test | Đạt | Bỏ qua | Lỗi |
|---|---|---:|---:|---:|---:|---:|
| **Unit** | gọi thẳng một hàm, không server, không database | 29 | 449 | 448 | 1 | 0 |
| **API** | gửi request HTTP qua `TestClient`, đi qua route → database → JSON | 29 | 488 | 462 | 26 | 0 |
| **E2E** | mở Chromium thật, bấm như người dùng | 1 | 3 | 3 | 0 | 0 |

## 3. Theo chức năng

| Nhóm chức năng | Số file | Số test | Đạt | Bỏ qua | Lỗi | Kết quả |
|---|---:|---:|---:|---:|---:|---|
| Tài khoản, phân quyền, bảo mật | 5 | 101 | 75 | 26 | 0 | Đạt |
| Trợ lý AI (chat, Agentic RAG) | 4 | 76 | 76 | 0 | 0 | Đạt |
| Lập lịch trình | 8 | 77 | 77 | 0 | 0 | Đạt |
| Agent và LLM (MAF, MCP/A2A) | 9 | 106 | 106 | 0 | 0 | Đạt |
| Tìm địa điểm | 19 | 453 | 453 | 0 | 0 | Đạt |
| Đường đi và chi phí | 6 | 79 | 79 | 0 | 0 | Đạt |
| Thời tiết | 3 | 35 | 35 | 0 | 0 | Đạt |
| Giao diện và vận hành | 5 | 13 | 12 | 1 | 0 | Đạt |
| **Tổng** | **59** | **940** | **913** | **27** | **0** | **Đạt** |

## 4. Chi tiết từng file

| Nhóm | File | Loại | Nội dung kiểm | Test | Đạt | Bỏ qua | Lỗi |
|---|---|---|---|---:|---:|---:|---:|
| Tài khoản, phân quyền, bảo mật | `test_accounts.py` | API |  | 48 | 25 | 23 | 0 |
| Tài khoản, phân quyền, bảo mật | `test_authorization.py` | API | Authorization: the policy engine (RBAC, ABAC, ReBAC, PBAC) and the routes that use it | 20 | 17 | 3 | 0 |
| Tài khoản, phân quyền, bảo mật | `test_error_messages.py` | API | What people see when a form is wrong or they are not signed in: Vietnamese, with field names | 4 | 4 | 0 | 0 |
| Tài khoản, phân quyền, bảo mật | `test_public_site.py` | API | The public, commercial site: pages at /, SEO files, security headers, daily AI quotas, contact form | 15 | 15 | 0 | 0 |
| Tài khoản, phân quyền, bảo mật | `test_saved_memory.py` | API | Saved preferences reach planning read-only, as data, and never block a plan | 14 | 14 | 0 | 0 |
| Trợ lý AI (chat, Agentic RAG) | `test_chat.py` | API |  | 23 | 23 | 0 | 0 |
| Trợ lý AI (chat, Agentic RAG) | `test_chat_answers.py` | Unit | What the AI assistant says: places near a landmark, weather with temperatures and what to bring, | 30 | 30 | 0 | 0 |
| Trợ lý AI (chat, Agentic RAG) | `test_knowledge.py` | Unit |  | 19 | 19 | 0 | 0 |
| Trợ lý AI (chat, Agentic RAG) | `test_ticket_prices.py` | Unit | Cited entrance fees: matched by name and city, sights only, one ticket per group | 4 | 4 | 0 | 0 |
| Lập lịch trình | `test_plan_jobs.py` | API | Plans as background jobs: start at once, poll the real stage, saved for a signed-in user | 6 | 6 | 0 | 0 |
| Lập lịch trình | `test_plan_quality.py` | Unit | Plan quality rules found by planning a real Huế trip with Gemini | 9 | 9 | 0 | 0 |
| Lập lịch trình | `test_planning.py` | API |  | 10 | 10 | 0 | 0 |
| Lập lịch trình | `test_planning_pattern.py` | API | Planning pattern: structured plan, submit gate, dependency execution, re-planning | 18 | 18 | 0 | 0 |
| Lập lịch trình | `test_routed_planner.py` | Unit |  | 4 | 4 | 0 | 0 |
| Lập lịch trình | `test_rule_scheduler.py` | Unit |  | 4 | 4 | 0 | 0 |
| Lập lịch trình | `test_self_check.py` | Unit | Metacognition: rule-based self-check of a draft, then LLM revision with feedback | 9 | 9 | 0 | 0 |
| Lập lịch trình | `test_workflow_orchestrator.py` | API | Orchestrator and WorkflowOrchestrator must behave identically | 17 | 17 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_agent_contracts.py` | Unit |  | 32 | 32 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_maf_specialists.py` | API | Place and Recommendation agents on Microsoft Agent Framework: fail-closed budgets, the submit gate | 17 | 17 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_maf_tools.py` | API | MafPlanner: the submit gate, budgets and request isolation of the day-scheduling LLM | 10 | 10 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_mcp_a2a.py` | API |  | 18 | 18 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_specialist_api.py` | API |  | 6 | 6 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_specialist_llm.py` | Unit |  | 6 | 6 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_specialists.py` | Unit |  | 9 | 9 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_telemetry.py` | Unit | One request = one trace: agent spans with MAF spans nested inside, no prompt content | 4 | 4 | 0 | 0 |
| Agent và LLM (MAF, MCP/A2A) | `test_tool_loop_retry.py` | Unit | Transient model-provider errors get one retry; budget and other agent errors never do | 4 | 4 | 0 | 0 |
| Tìm địa điểm | `test_browser_places.py` | API |  | 19 | 19 | 0 | 0 |
| Tìm địa điểm | `test_destination_names.py` | Unit | Second tries for destinations the map search does not know | 15 | 15 | 0 | 0 |
| Tìm địa điểm | `test_geo_places.py` | API |  | 16 | 16 | 0 | 0 |
| Tìm địa điểm | `test_google_rich_places.py` | API | Google Places (New) rich fields, budget estimates from price ranges, stays and photo proxy | 5 | 5 | 0 | 0 |
| Tìm địa điểm | `test_live_place_agent.py` | API |  | 19 | 19 | 0 | 0 |
| Tìm địa điểm | `test_live_sources.py` | Unit | Search sources: Photon first, live OpenStreetMap (Nominatim) when Photon is down; closed places never shown | 11 | 11 | 0 | 0 |
| Tìm địa điểm | `test_locality_regressions.py` | Unit | Regression contracts for real-world resolver failures found in the audit | 18 | 18 | 0 | 0 |
| Tìm địa điểm | `test_official_place.py` | Unit |  | 8 | 8 | 0 | 0 |
| Tìm địa điểm | `test_open_data_provider.py` | API | Keyless live provider: picks a locality, merges POI categories, maps the forecast | 38 | 38 | 0 | 0 |
| Tìm địa điểm | `test_osm_places.py` | API |  | 17 | 17 | 0 | 0 |
| Tìm địa điểm | `test_place_agent.py` | API |  | 14 | 14 | 0 | 0 |
| Tìm địa điểm | `test_place_agent_eval.py` | Unit |  | 2 | 2 | 0 | 0 |
| Tìm địa điểm | `test_place_agent_standard.py` | Unit | Place Agent standard: one budget source, no repeated queries, no false "no results" | 7 | 7 | 0 | 0 |
| Tìm địa điểm | `test_place_cache.py` | Unit | A complete place search is kept a day per destination; degraded ones are not | 4 | 4 | 0 | 0 |
| Tìm địa điểm | `test_place_media.py` | Unit | Wikipedia photos only when the article clearly is the place; Google photos only via allowlist | 19 | 19 | 0 | 0 |
| Tìm địa điểm | `test_places.py` | API |  | 13 | 13 | 0 | 0 |
| Tìm địa điểm | `test_recommendation_scoring.py` | API |  | 24 | 24 | 0 | 0 |
| Tìm địa điểm | `test_region_catalog_coverage.py` | Unit | Every catalog region is tested locally; these tests do NOT claim live POI coverage | 194 | 194 | 0 | 0 |
| Tìm địa điểm | `test_vietnam_regions.py` | API |  | 10 | 10 | 0 | 0 |
| Đường đi và chi phí | `test_budget_agent.py` | Unit | Budget agent: whole-trip estimate, verdict against the budget, savings and "what if" parsing | 10 | 10 | 0 | 0 |
| Đường đi và chi phí | `test_day_route.py` | API | Shorter days (sights between meals reordered) and the day route API used by the day map | 8 | 8 | 0 | 0 |
| Đường đi và chi phí | `test_route_evaluation.py` | Unit |  | 1 | 1 | 0 | 0 |
| Đường đi và chi phí | `test_routing.py` | Unit |  | 7 | 7 | 0 | 0 |
| Đường đi và chi phí | `test_routing_extended.py` | API |  | 21 | 21 | 0 | 0 |
| Đường đi và chi phí | `test_trip_budget.py` | API |  | 32 | 32 | 0 | 0 |
| Thời tiết | `test_browser_weather.py` | API |  | 24 | 24 | 0 | 0 |
| Thời tiết | `test_weather_history.py` | Unit | Past years' weather for trip days beyond the 16-day forecast | 7 | 7 | 0 | 0 |
| Thời tiết | `test_weather_met.py` | Unit | MET Norway as the backup weather source when Open-Meteo fails | 4 | 4 | 0 | 0 |
| Giao diện và vận hành | `test_check_live_site.py` | Unit | scripts/check_live_site.py against a real server (demo mode), so the live check cannot rot | 5 | 5 | 0 | 0 |
| Giao diện và vận hành | `test_coverage_audit_harness.py` | API | The recorder must not introduce source failures or bypass request budgets | 2 | 2 | 0 | 0 |
| Giao diện và vận hành | `test_failures.py` | Unit |  | 2 | 2 | 0 | 0 |
| Giao diện và vận hành | `test_open_hours.py` | Unit | frontend open-hours.js: open now / closed from OpenStreetMap hours, in Vietnam time (run with Node) | 1 | 0 | 1 | 0 |
| Giao diện và vận hành | `test_ui_e2e.py` | E2E | End-to-end UI test in a real browser (Playwright): the product flows a user and an admin take | 3 | 3 | 0 | 0 |
