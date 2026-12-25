-- Real depot written by FolioSimLab v1.3.0 (synthetic data), see test_backup.py.
BEGIN TRANSACTION;
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
INSERT INTO "alembic_version" VALUES('0022');
CREATE TABLE benchmark_registration (
        id TEXT NOT NULL, version INTEGER NOT NULL, content_hash TEXT NOT NULL,
        definition TEXT NOT NULL, registered_at TEXT NOT NULL,
        PRIMARY KEY (id, version));
CREATE TABLE decision (
        id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        day TEXT NOT NULL, ordinal INTEGER NOT NULL, kind TEXT NOT NULL,
        strategy_ref TEXT NOT NULL, outcome TEXT NOT NULL, reason_key TEXT,
        payload TEXT NOT NULL, config_version INTEGER NOT NULL DEFAULT 1);
INSERT INTO "decision" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c:2021-03-01:1','64bfcf66bfac4c23856c3b78cf24bf2c','2021-03-01',1,'opening','hold@1','executed',NULL,'{"as_of": "2021-03-01", "cost": "120.00", "data_ref": "bar:t:AAA:2021-03-01", "instrument_id": "AAA", "price": "30.00000000", "price_date": "2021-03-01", "quantity": "6", "value": "180.00"}',1);
INSERT INTO "decision" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c:2021-06-01:1','64bfcf66bfac4c23856c3b78cf24bf2c','2021-06-01',1,'dividend','hold@1','executed',NULL,'{"data_ref": "action:t:AAA:2021-06-01:dividend", "gross": "6.00", "instrument_id": "AAA", "mode": "reinvest", "net_after_tax": "4.42", "payout": "0.00", "reinvest": "4.42"}',1);
INSERT INTO "decision" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c:2021-06-01:2','64bfcf66bfac4c23856c3b78cf24bf2c','2021-06-01',2,'dividend_reinvest','hold@1','executed',NULL,'{"amount": "4.42", "data_ref": "bar:t:AAA:2021-06-01", "execution": "order", "fee": "1.00", "instrument_id": "AAA", "price": "30.00000000", "quantity": "0.114000", "rationale": "dividend reinvestment", "side": "buy", "value": "3.42"}',1);
INSERT INTO "decision" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c:2021-09-01:1','64bfcf66bfac4c23856c3b78cf24bf2c','2021-09-01',1,'dividend','hold@1','executed',NULL,'{"data_ref": "action:t:AAA:2021-09-01:dividend", "gross": "6.11", "instrument_id": "AAA", "mode": "reinvest", "net_after_tax": "4.49", "payout": "0.00", "reinvest": "4.49"}',1);
INSERT INTO "decision" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c:2021-09-01:2','64bfcf66bfac4c23856c3b78cf24bf2c','2021-09-01',2,'dividend_reinvest','hold@1','executed',NULL,'{"amount": "4.49", "data_ref": "bar:t:AAA:2021-09-01", "execution": "order", "fee": "1.00", "instrument_id": "AAA", "price": "30.00000000", "quantity": "0.116333", "rationale": "dividend reinvestment", "side": "buy", "value": "3.49"}',1);
CREATE TABLE decision_explanation (
        decision_id TEXT NOT NULL REFERENCES decision(id), model TEXT NOT NULL,
        prompt_version INTEGER NOT NULL, source TEXT NOT NULL, sentences TEXT NOT NULL,
        fallback_reason TEXT, violations TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (decision_id, model, prompt_version));
CREATE TABLE document (
        sha256 TEXT PRIMARY KEY CHECK (length(sha256) = 64),
        title TEXT NOT NULL, entity_id TEXT NOT NULL, source TEXT,
        published_at TEXT, available_at TEXT NOT NULL, media_type TEXT NOT NULL,
        licence_note TEXT, size INTEGER NOT NULL, imported_at TEXT NOT NULL);
CREATE TABLE document_section (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_sha256 TEXT NOT NULL REFERENCES document(sha256),
        ordinal INTEGER NOT NULL, heading TEXT, text TEXT NOT NULL,
        char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
        UNIQUE (document_sha256, ordinal));
PRAGMA writable_schema=ON;
INSERT INTO sqlite_master(type,name,tbl_name,rootpage,sql)VALUES('table','document_section_fts','document_section_fts',0,'CREATE VIRTUAL TABLE document_section_fts USING fts5(heading, text, content=''document_section'', content_rowid=''id'', tokenize=''unicode61 remove_diacritics 2'')');
CREATE TABLE 'document_section_fts_config'(k PRIMARY KEY, v) WITHOUT ROWID;
INSERT INTO "document_section_fts_config" VALUES('version',4);
CREATE TABLE 'document_section_fts_data'(id INTEGER PRIMARY KEY, block BLOB);
INSERT INTO "document_section_fts_data" VALUES(1,X'');
INSERT INTO "document_section_fts_data" VALUES(10,X'00000000000000');
CREATE TABLE 'document_section_fts_docsize'(id INTEGER PRIMARY KEY, sz BLOB);
CREATE TABLE 'document_section_fts_idx'(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID;
CREATE TABLE fact (
        id TEXT PRIMARY KEY, entity_id TEXT NOT NULL, field TEXT NOT NULL,
        value_decimal TEXT, value_text TEXT, unit TEXT, period TEXT NOT NULL,
        available_at TEXT NOT NULL,
        document_sha256 TEXT NOT NULL REFERENCES document(sha256),
        section_ordinal INTEGER NOT NULL, char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
        quote TEXT NOT NULL, method TEXT NOT NULL, confidence TEXT,
        status TEXT NOT NULL CHECK (status IN ('proposed','accepted','rejected')),
        reason_key TEXT, created_at TEXT NOT NULL, decided_at TEXT,
        CHECK ((value_decimal IS NULL) <> (value_text IS NULL)),
        CHECK (char_start >= 0 AND char_end > char_start));
CREATE TABLE fund_holding (
        version_id INTEGER NOT NULL REFERENCES fund_holdings_version(id),
        line INTEGER NOT NULL, constituent_isin TEXT, name TEXT,
        weight_percent TEXT NOT NULL, currency TEXT, sector TEXT, country TEXT,
        PRIMARY KEY (version_id, line));
CREATE TABLE fund_holdings_version (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        instrument_id TEXT NOT NULL REFERENCES instrument(id),
        as_of TEXT NOT NULL, source TEXT NOT NULL, file_sha256 TEXT NOT NULL,
        imported_at TEXT NOT NULL, row_count INTEGER NOT NULL,
        UNIQUE (instrument_id, as_of, file_sha256));
CREATE TABLE gate_registration (version INTEGER PRIMARY KEY, content_hash TEXT NOT NULL, definition TEXT NOT NULL, registered_at TEXT NOT NULL);
CREATE TABLE instrument (
        id TEXT PRIMARY KEY, isin TEXT, ticker TEXT, type TEXT NOT NULL,
        currency TEXT NOT NULL, fund_type TEXT, dividend_country TEXT);
INSERT INTO "instrument" VALUES('AAA','DE000SYNTH01',NULL,'stock','EUR',NULL,NULL);
CREATE TABLE instrument_tickers (
	instrument_id VARCHAR NOT NULL, 
	provider VARCHAR NOT NULL, 
	ticker VARCHAR NOT NULL, 
	PRIMARY KEY (instrument_id, provider), 
	FOREIGN KEY(instrument_id) REFERENCES instruments (id)
);
CREATE TABLE instruments (
	id VARCHAR NOT NULL, 
	isin VARCHAR, 
	name VARCHAR NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	type VARCHAR NOT NULL, 
	fund_tax_type VARCHAR, dividend_country TEXT, data_from TEXT, user_added INTEGER NOT NULL DEFAULT 0, 
	PRIMARY KEY (id), 
	UNIQUE (isin)
);
INSERT INTO "instruments" VALUES('AAA','DE000SYNTH01','Synthetic AAA','EUR','equity',NULL,NULL,NULL,0);
INSERT INTO "instruments" VALUES('BBB','DE000SYNTH02','Synthetic BBB','EUR','equity',NULL,NULL,NULL,0);
INSERT INTO "instruments" VALUES('FFF','IE000SYNTH03','Synthetic fund','EUR','etf','equity_fund',NULL,NULL,0);
CREATE TABLE ledger_cash (
        portfolio_id TEXT NOT NULL, currency TEXT NOT NULL, cents INTEGER NOT NULL,
        PRIMARY KEY (portfolio_id, currency));
INSERT INTO "ledger_cash" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','EUR',10000);
CREATE TABLE ledger_event (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        sequence INTEGER NOT NULL, event_time TEXT NOT NULL, type TEXT NOT NULL,
        causation_id TEXT, decision_id TEXT, data_ref TEXT, payload TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, sequence));
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',1,'2021-03-01T00:00:00.000000+00:00','TransferIn','opening_positions','64bfcf66bfac4c23856c3b78cf24bf2c:2021-03-01:1','bar:t:AAA:2021-03-01','{"acquired_on": null, "cost": {"amount": "120.00", "currency": "EUR"}, "instrument_id": "AAA", "price": "30.00000000", "quantity": "6", "tradable": true, "value": {"amount": "180.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',2,'2021-06-01T00:00:00.000000+00:00','DividendPaid',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-06-01:1','action:t:AAA:2021-06-01:dividend','{"gross": {"amount": "6.00", "currency": "EUR"}, "instrument_id": "AAA", "net": {"amount": "6.00", "currency": "EUR"}, "withholding": {"amount": "0.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',3,'2021-06-01T00:00:00.000000+00:00','TaxPaid','64bfcf66bfac4c23856c3b78cf24bf2c:2',NULL,NULL,'{"amount": {"amount": "1.50", "currency": "EUR"}, "kind": "kapest"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',4,'2021-06-01T00:00:00.000000+00:00','TaxPaid','64bfcf66bfac4c23856c3b78cf24bf2c:2',NULL,NULL,'{"amount": {"amount": "0.08", "currency": "EUR"}, "kind": "soli"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',5,'2021-06-01T00:00:00.000000+00:00','Buy',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-06-01:2','bar:t:AAA:2021-06-01','{"currency": "EUR", "instrument_id": "AAA", "price": "30.00000000", "quantity": "0.114000"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',6,'2021-06-01T00:00:00.000000+00:00','Fee',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-06-01:2','bar:t:AAA:2021-06-01','{"amount": {"amount": "1.00", "currency": "EUR"}, "instrument_id": "AAA"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',7,'2021-09-01T00:00:00.000000+00:00','DividendPaid',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-09-01:1','action:t:AAA:2021-09-01:dividend','{"gross": {"amount": "6.11", "currency": "EUR"}, "instrument_id": "AAA", "net": {"amount": "6.11", "currency": "EUR"}, "withholding": {"amount": "0.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',8,'2021-09-01T00:00:00.000000+00:00','TaxPaid','64bfcf66bfac4c23856c3b78cf24bf2c:7',NULL,NULL,'{"amount": {"amount": "1.53", "currency": "EUR"}, "kind": "kapest"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',9,'2021-09-01T00:00:00.000000+00:00','TaxPaid','64bfcf66bfac4c23856c3b78cf24bf2c:7',NULL,NULL,'{"amount": {"amount": "0.09", "currency": "EUR"}, "kind": "soli"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',10,'2021-09-01T00:00:00.000000+00:00','Buy',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-09-01:2','bar:t:AAA:2021-09-01','{"currency": "EUR", "instrument_id": "AAA", "price": "30.00000000", "quantity": "0.116333"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',11,'2021-09-01T00:00:00.000000+00:00','Fee',NULL,'64bfcf66bfac4c23856c3b78cf24bf2c:2021-09-01:2','bar:t:AAA:2021-09-01','{"amount": {"amount": "1.00", "currency": "EUR"}, "instrument_id": "AAA"}');
INSERT INTO "ledger_event" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',12,'2021-09-01T00:00:00.000000+00:00','Deposit',NULL,NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}, "source": "real"}');
CREATE TABLE ledger_lot (
        portfolio_id TEXT NOT NULL, lot_id INTEGER NOT NULL, instrument_id TEXT NOT NULL,
        acquired_at TEXT NOT NULL, quantity TEXT NOT NULL, cost_cents INTEGER NOT NULL,
        currency TEXT NOT NULL, PRIMARY KEY (portfolio_id, lot_id));
INSERT INTO "ledger_lot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',1,'AAA','2020-12-31T00:00:00.000000+00:00','6',12000,'EUR');
INSERT INTO "ledger_lot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',5,'AAA','2021-06-01T00:00:00.000000+00:00','0.114000',442,'EUR');
INSERT INTO "ledger_lot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',10,'AAA','2021-09-01T00:00:00.000000+00:00','0.116333',449,'EUR');
CREATE TABLE ledger_realised (
        portfolio_id TEXT NOT NULL, sell_sequence INTEGER NOT NULL, lot_id INTEGER NOT NULL,
        instrument_id TEXT NOT NULL, sold_at TEXT NOT NULL, quantity TEXT NOT NULL,
        cost_cents INTEGER NOT NULL, proceeds_cents INTEGER NOT NULL, currency TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, sell_sequence, lot_id));
CREATE TABLE model_calibration (model_id TEXT NOT NULL, version INTEGER NOT NULL,
        path TEXT NOT NULL, sha256 TEXT NOT NULL, html_path TEXT NOT NULL,
        html_sha256 TEXT NOT NULL,
        PRIMARY KEY (model_id, version, sha256),
        FOREIGN KEY (model_id, version) REFERENCES model_version(model_id, version));
CREATE TABLE model_status_event (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, model_id TEXT NOT NULL, version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('candidate','champion','retired')),
        gate_results TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL, gate_version INTEGER, gate_hash TEXT,
        FOREIGN KEY (model_id, version) REFERENCES model_version(model_id, version));
CREATE TABLE model_version (
        model_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL,
        hyperparameters TEXT NOT NULL, training_start TEXT NOT NULL, training_end TEXT NOT NULL,
        feature_set_id TEXT NOT NULL, benchmark_id TEXT NOT NULL, code_version TEXT NOT NULL,
        metrics TEXT NOT NULL, artifact_path TEXT NOT NULL, artifact_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL, PRIMARY KEY (model_id, version));
CREATE TABLE portfolio (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, base_currency TEXT NOT NULL,
        created_at TEXT NOT NULL, start_date TEXT NOT NULL, strategy_ref TEXT,
        allow_negative_cash INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'simulation', archived INTEGER NOT NULL DEFAULT 0);
INSERT INTO "portfolio" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','Echt','EUR','2026-12-25T07:07:57.166848+00:00','2021-03-01','hold@1',0,'real',0);
CREATE TABLE portfolio_shadow (
            shadow_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
            alternative TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (source_id, alternative));
CREATE TABLE provider_errors (
	id INTEGER NOT NULL, 
	provider VARCHAR NOT NULL, 
	instrument_id VARCHAR, 
	occurred_at VARCHAR NOT NULL, 
	message_key VARCHAR NOT NULL, 
	detail VARCHAR DEFAULT '' NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE savings_plan_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        plans TEXT NOT NULL, PRIMARY KEY (portfolio_id, version));
CREATE TABLE scheduler_run (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL,
            started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}');
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sim_portfolio (
        portfolio_id TEXT PRIMARY KEY REFERENCES portfolio(id),
        config TEXT NOT NULL, last_day TEXT);
INSERT INTO "sim_portfolio" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','{"broker_profile":"neobroker","church_tax_rate":"0","dividend_mode":"reinvest","execution":"close","fee_profile":{"flat":"1.00","free_savings_plans":true,"is_example":true,"maximum":null,"minimum":"0","name":"Neobroker (example)","percent":"0","savings_plan_flat":"0","savings_plan_percent":"0"},"freistellungsauftrag_share":"0","instruments":["AAA"],"joint":false,"max_direct_stock_allocation":null,"max_monthly_turnover":null,"max_position_weight":null,"max_single_stock_weight":null,"min_cash_weight":null,"opening_positions":[{"acquired":null,"avg_cost":"20","instrument_id":"AAA","manual_price":null,"quantity":"6","tradable":true}],"reinvest_share":"1","savings_amount":"0","savings_day":1,"start_capital":"0","start_date":"2021-03-01","strategy":{"kind":"hold"},"withdrawal":null,"split_rules_from":0,"credit_rules_from":"0001-01-01","late_actions_from":"0001-01-01","order_rules_from":"0001-01-01","split_totals_from":"0001-01-01","sale_rules_from":"0001-01-01"}','2021-09-01');
CREATE TABLE sim_price_basis (
        portfolio_id TEXT NOT NULL REFERENCES sim_portfolio(portfolio_id),
        instrument_id TEXT NOT NULL, closes TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, instrument_id));
INSERT INTO "sim_price_basis" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','AAA','{"t|2021-03-01":[["","30.00000000"]],"t|2021-03-02":[["","30.00000000"]],"t|2021-03-03":[["","30.00000000"]],"t|2021-04-01":[["","40.00000000"]],"t|2021-06-01":[["","30.00000000"]],"t|2021-09-01":[["","30.00000000"]]}');
CREATE TABLE strategy_config_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        strategy TEXT NOT NULL, guardrails TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, version));
INSERT INTO "strategy_config_version" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c',1,'2021-03-01','2026-12-25T07:07:57.174474+00:00','initial','{"kind": "hold"}','{"max_direct_stock_allocation": null, "max_monthly_turnover": null, "max_position_weight": null, "max_single_stock_weight": null, "min_cash_weight": null, "reinvest_min_amount": null}');
CREATE TABLE valuation_snapshot (
        portfolio_id TEXT NOT NULL, day TEXT NOT NULL, cash_cents INTEGER NOT NULL,
        positions_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
        unpriced INTEGER NOT NULL, PRIMARY KEY (portfolio_id, day));
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-03-01',0,18000,18000,0);
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-03-02',0,18000,18000,0);
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-03-03',0,18000,18000,0);
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-04-01',0,24000,24000,0);
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-06-01',0,18342,18342,0);
INSERT INTO "valuation_snapshot" VALUES('64bfcf66bfac4c23856c3b78cf24bf2c','2021-09-01',10000,18691,28691,0);
CREATE TABLE variant_decision (
        id TEXT PRIMARY KEY, evaluation_id TEXT NOT NULL REFERENCES variant_evaluation(id),
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), variant_id TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('adopted','rejected')),
        reason_key TEXT, gate_results TEXT NOT NULL, config_version INTEGER,
        created_at TEXT NOT NULL, UNIQUE (evaluation_id, variant_id, outcome));
CREATE TABLE variant_evaluation (
        id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        base_version INTEGER NOT NULL, created_at TEXT NOT NULL,
        gate_version INTEGER NOT NULL, gate_hash TEXT NOT NULL,
        n_trials INTEGER NOT NULL, result TEXT NOT NULL);
CREATE INDEX ix_ledger_event_time ON ledger_event (portfolio_id, event_time);
CREATE TRIGGER ledger_event_no_update BEFORE UPDATE ON ledger_event
        BEGIN SELECT RAISE(ABORT, 'ledger events are immutable'); END;
CREATE TRIGGER ledger_event_no_delete BEFORE DELETE ON ledger_event
        BEGIN SELECT RAISE(ABORT, 'ledger events are immutable'); END;
CREATE INDEX ix_decision_day ON decision (portfolio_id, day, ordinal);
CREATE TRIGGER decision_no_update BEFORE UPDATE ON decision
        BEGIN SELECT RAISE(ABORT, 'decision records are immutable'); END;
CREATE TRIGGER decision_no_delete BEFORE DELETE ON decision
        BEGIN SELECT RAISE(ABORT, 'decision records are immutable'); END;
CREATE TRIGGER strategy_config_version_no_update BEFORE UPDATE ON strategy_config_version
        BEGIN SELECT RAISE(ABORT, 'strategy config versions are immutable'); END;
CREATE TRIGGER strategy_config_version_no_delete BEFORE DELETE ON strategy_config_version
        BEGIN SELECT RAISE(ABORT, 'strategy config versions are immutable'); END;
CREATE TRIGGER model_version_no_update BEFORE UPDATE ON model_version
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END;
CREATE TRIGGER model_version_no_delete BEFORE DELETE ON model_version
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END;
CREATE TRIGGER model_status_event_no_update BEFORE UPDATE ON model_status_event
        BEGIN SELECT RAISE(ABORT, 'model status events are immutable'); END;
CREATE TRIGGER model_status_event_no_delete BEFORE DELETE ON model_status_event
        BEGIN SELECT RAISE(ABORT, 'model status events are immutable'); END;
CREATE TRIGGER benchmark_registration_no_update BEFORE UPDATE ON benchmark_registration
        BEGIN SELECT RAISE(ABORT, 'benchmark registrations are immutable'); END;
CREATE TRIGGER benchmark_registration_no_delete BEFORE DELETE ON benchmark_registration
        BEGIN SELECT RAISE(ABORT, 'benchmark registrations are immutable'); END;
CREATE TRIGGER gate_registration_no_update BEFORE UPDATE ON gate_registration BEGIN SELECT RAISE(ABORT, 'gate registrations are immutable'); END;
CREATE TRIGGER gate_registration_no_delete BEFORE DELETE ON gate_registration BEGIN SELECT RAISE(ABORT, 'gate registrations are immutable'); END;
CREATE TRIGGER model_calibration_no_update BEFORE UPDATE ON model_calibration BEGIN SELECT RAISE(ABORT, 'calibration reports are immutable'); END;
CREATE TRIGGER model_calibration_no_delete BEFORE DELETE ON model_calibration BEGIN SELECT RAISE(ABORT, 'calibration reports are immutable'); END;
CREATE TRIGGER fund_holdings_version_no_update BEFORE UPDATE ON fund_holdings_version BEGIN SELECT RAISE(ABORT, 'fund holdings are immutable'); END;
CREATE TRIGGER fund_holdings_version_no_delete BEFORE DELETE ON fund_holdings_version BEGIN SELECT RAISE(ABORT, 'fund holdings are immutable'); END;
CREATE TRIGGER fund_holding_no_update BEFORE UPDATE ON fund_holding BEGIN SELECT RAISE(ABORT, 'fund holdings are immutable'); END;
CREATE TRIGGER fund_holding_no_delete BEFORE DELETE ON fund_holding BEGIN SELECT RAISE(ABORT, 'fund holdings are immutable'); END;
CREATE UNIQUE INDEX variant_decision_one_adoption ON variant_decision(evaluation_id) WHERE outcome='adopted';
CREATE TRIGGER variant_evaluation_no_update BEFORE UPDATE ON variant_evaluation BEGIN SELECT RAISE(ABORT, 'variant_evaluation rows are immutable'); END;
CREATE TRIGGER variant_evaluation_no_delete BEFORE DELETE ON variant_evaluation BEGIN SELECT RAISE(ABORT, 'variant_evaluation rows are immutable'); END;
CREATE TRIGGER variant_decision_no_update BEFORE UPDATE ON variant_decision BEGIN SELECT RAISE(ABORT, 'variant_decision rows are immutable'); END;
CREATE TRIGGER variant_decision_no_delete BEFORE DELETE ON variant_decision BEGIN SELECT RAISE(ABORT, 'variant_decision rows are immutable'); END;
CREATE INDEX document_entity ON document(entity_id, available_at);
CREATE TRIGGER document_section_fts_insert AFTER INSERT ON document_section BEGIN INSERT INTO document_section_fts(rowid, heading, text) VALUES (new.id, new.heading, new.text); END;
CREATE INDEX fact_entity ON fact(entity_id, available_at);
CREATE TRIGGER document_no_update BEFORE UPDATE ON document BEGIN SELECT RAISE(ABORT, 'document rows are immutable'); END;
CREATE TRIGGER document_no_delete BEFORE DELETE ON document BEGIN SELECT RAISE(ABORT, 'document rows are immutable'); END;
CREATE TRIGGER document_section_no_update BEFORE UPDATE ON document_section BEGIN SELECT RAISE(ABORT, 'document_section rows are immutable'); END;
CREATE TRIGGER document_section_no_delete BEFORE DELETE ON document_section BEGIN SELECT RAISE(ABORT, 'document_section rows are immutable'); END;
CREATE TRIGGER fact_guard BEFORE UPDATE ON fact WHEN OLD.status <> 'proposed' OR NEW.status = 'proposed' OR NEW.id IS NOT OLD.id OR NEW.entity_id IS NOT OLD.entity_id OR NEW.field IS NOT OLD.field OR NEW.value_decimal IS NOT OLD.value_decimal OR NEW.value_text IS NOT OLD.value_text OR NEW.unit IS NOT OLD.unit OR NEW.period IS NOT OLD.period OR NEW.available_at IS NOT OLD.available_at OR NEW.document_sha256 IS NOT OLD.document_sha256 OR NEW.section_ordinal IS NOT OLD.section_ordinal OR NEW.char_start IS NOT OLD.char_start OR NEW.char_end IS NOT OLD.char_end OR NEW.quote IS NOT OLD.quote OR NEW.method IS NOT OLD.method OR NEW.confidence IS NOT OLD.confidence OR NEW.created_at IS NOT OLD.created_at BEGIN SELECT RAISE(ABORT, 'fact rows are immutable'); END;
CREATE TRIGGER fact_no_delete BEFORE DELETE ON fact BEGIN SELECT RAISE(ABORT, 'fact rows are immutable'); END;
CREATE TRIGGER decision_explanation_no_update BEFORE UPDATE ON decision_explanation BEGIN SELECT RAISE(ABORT, 'decision_explanation rows are immutable'); END;
CREATE TRIGGER decision_explanation_no_delete BEFORE DELETE ON decision_explanation BEGIN SELECT RAISE(ABORT, 'decision_explanation rows are immutable'); END;
CREATE TRIGGER savings_plan_version_no_update BEFORE UPDATE ON savings_plan_version
        BEGIN SELECT RAISE(ABORT, 'savings plan versions are immutable'); END;
CREATE TRIGGER savings_plan_version_no_delete BEFORE DELETE ON savings_plan_version
        BEGIN SELECT RAISE(ABORT, 'savings plan versions are immutable'); END;
PRAGMA writable_schema=OFF;
DELETE FROM "sqlite_sequence";
COMMIT;
