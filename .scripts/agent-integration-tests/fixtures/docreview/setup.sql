-- Shared e2e fixture for appkit-document-processing-review (see the validate-templates skill).
-- The app only accepts plain catalog.schema.table names (no hyphens), so it gets its own
-- underscore-named schema. The page image lives in a SUBFOLDER of the shared app's uc-volume,
-- which is the case the template's path handling has to get right.
CREATE SCHEMA IF NOT EXISTS main.apps_e2e_docreview
  COMMENT 'app-templates e2e: appkit-document-processing-review deploy validation';

-- One ai_extract-shaped document, citing the page image.
CREATE OR REPLACE TABLE main.apps_e2e_docreview.input (id STRING, response VARIANT);
INSERT INTO main.apps_e2e_docreview.input
SELECT 'e2e-doc-1', parse_json('{
  "response": {
    "merchant_name": {"value": "E2E Test Merchant", "confidence_score": 0.97, "citation_ids": [1]},
    "total_amount":  {"value": "42.00",             "confidence_score": 0.61, "citation_ids": [1]}
  },
  "metadata": {
    "citations": [{"id": 1, "bbox": [{"coord": [50, 60, 550, 140], "page_id": 0}]}],
    "pages": [{"id": 0, "image_uri": "/Volumes/main/apps-e2e-template-schema/apps-e2e-templates/docreview-e2e/page0.png"}]
  }
}');

-- The two output objects, as the template's setup/setup.sql creates them
-- (<INPUT_TABLE> = main.apps_e2e_docreview.input, <INPUT_LEAF> = input).
CREATE TABLE IF NOT EXISTS main.apps_e2e_docreview.input_approved_log (
  id                STRING    NOT NULL,
  approver          STRING    NOT NULL,
  approved_at       TIMESTAMP NOT NULL,
  approved_response VARIANT,
  CONSTRAINT input_approved_log_pk PRIMARY KEY (id, approver, approved_at) RELY
)
CLUSTER BY (id)
TBLPROPERTIES ('delta.appendOnly' = 'true');

CREATE OR REPLACE VIEW main.apps_e2e_docreview.input_approved AS
SELECT i.id, i.response, a.latest_approved_response, a.latest_approved_at, a.latest_approver,
       coalesce(a.approval_count, 0) AS approval_count
FROM main.apps_e2e_docreview.input i
LEFT JOIN (
  SELECT id,
         max_by(approved_response, struct(approved_at, approver)) AS latest_approved_response,
         max_by(approved_at, struct(approved_at, approver))       AS latest_approved_at,
         max_by(approver, struct(approved_at, approver))          AS latest_approver,
         count(*)                                                 AS approval_count
  FROM main.apps_e2e_docreview.input_approved_log
  GROUP BY id
) a ON a.id = i.id;
