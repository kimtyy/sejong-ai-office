-- =====================================================================
-- 6-M2: 식자재 매입 품목 분석용 읽기 전용 뷰 (ai_office.purchase_items)
-- 목적: public.purchase_records.items(JSONB)를 펼쳐 식자재·주류 전체
--       매입 품목과 메뉴 판매량(ai_office.menu_sales)의 투입 비율을 분석한다.
-- 권한: ai_office_reader 계정에 SELECT(읽기 전용)만 부여한다.
-- 기준: 설맥 store_id, amount > 0 (부가세 포함 기준 — ai_office.purchases와 혼용 금지)
--       숫자 아닌 quantity/amount는 0 처리하고 원문은 quantity_raw로 보존,
--       items가 배열이 아닌 행은 빈 배열로 건너뛴다.
-- 되돌리는 법:
--       DROP VIEW IF EXISTS ai_office.purchase_items;
-- =====================================================================

CREATE OR REPLACE VIEW ai_office.purchase_items AS
SELECT
    date,
    vendor,
    category,
    name,
    quantity,
    unit,
    amount,
    quantity_raw
FROM (
    SELECT
        p.date,
        p.vendor_name AS vendor,
        p.category::text AS category,
        i.value ->> 'name'::text AS name,
        CASE
            WHEN replace(i.value ->> 'quantity'::text, ','::text, ''::text) ~ '^-?[0-9]+(\.[0-9]+)?$'::text
                THEN replace(i.value ->> 'quantity'::text, ','::text, ''::text)::numeric
            ELSE 0::numeric
        END AS quantity,
        NULLIF(i.value ->> 'unit'::text, ''::text) AS unit,
        CASE
            WHEN replace(i.value ->> 'amount'::text, ','::text, ''::text) ~ '^-?[0-9]+(\.[0-9]+)?$'::text
                THEN replace(i.value ->> 'amount'::text, ','::text, ''::text)::numeric
            ELSE 0::numeric
        END AS amount,
        i.value ->> 'quantity'::text AS quantity_raw
    FROM public.purchase_records p
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE
            WHEN jsonb_typeof(p.items) = 'array'::text THEN p.items
            ELSE '[]'::jsonb
        END
    ) i(value)
    WHERE p.store_id = '23197c4f-5bec-40e2-b494-826083721faa'::uuid
) t
WHERE amount > 0::numeric;

GRANT SELECT ON ai_office.purchase_items TO ai_office_reader;
