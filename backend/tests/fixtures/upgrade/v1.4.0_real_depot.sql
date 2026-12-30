BEGIN TRANSACTION;
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL,
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
INSERT INTO "alembic_version" VALUES('0024');
CREATE TABLE benchmark_registration (
        id TEXT NOT NULL, version INTEGER NOT NULL, content_hash TEXT NOT NULL,
        definition TEXT NOT NULL, registered_at TEXT NOT NULL,
        PRIMARY KEY (id, version));
INSERT INTO "benchmark_registration" VALUES('msci-world',1,'8103234c0f69b6cdf0657da76c46411a0a4486e9574fad47d4e23694679550cf','{"currency": "EUR", "id": "msci-world", "instruments": ["IE00B4L5Y983"], "kind": "single_instrument", "rebalancing": "cashflow", "version": 1, "weights": {"IE00B4L5Y983": "1"}}','2026-12-30T04:01:19.371856+00:00');
INSERT INTO "benchmark_registration" VALUES('world-allworld-50-50',1,'f12551891c4c4094f0f673798b694c6bfbe82a6c1031f42967eb61ec036d3eca','{"currency": "EUR", "id": "world-allworld-50-50", "instruments": ["IE00B4L5Y983", "IE00BK5BQT80"], "kind": "passive", "rebalancing": "cashflow", "version": 1, "weights": {"IE00B4L5Y983": "0.5", "IE00BK5BQT80": "0.5"}}','2026-12-30T04:01:19.371856+00:00');
CREATE TABLE decision (
        id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        day TEXT NOT NULL, ordinal INTEGER NOT NULL, kind TEXT NOT NULL,
        strategy_ref TEXT NOT NULL, outcome TEXT NOT NULL, reason_key TEXT,
        payload TEXT NOT NULL, config_version INTEGER NOT NULL DEFAULT 1);
INSERT INTO "decision" VALUES('c2376f66159741f397b46eb7cc136c89:2021-03-01:1','c2376f66159741f397b46eb7cc136c89','2021-03-01',1,'opening','hold@1','executed',NULL,'{"as_of": "2021-03-01", "cost": "1600.00", "data_ref": "bar:t:IE00B4L5Y983:2021-03-01", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "price_date": "2021-03-01", "quantity": "40", "value": "2000.00"}',1);
INSERT INTO "decision" VALUES('c2376f66159741f397b46eb7cc136c89:2021-03-01:2','c2376f66159741f397b46eb7cc136c89','2021-03-01',2,'opening','hold@1','executed',NULL,'{"as_of": "2021-03-01", "cost": "1000.00", "data_ref": "bar:t:STK:2021-03-01", "instrument_id": "STK", "price": "20.00000000", "price_date": "2021-03-01", "quantity": "100", "value": "2000.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-03-01:1','19a6808ec475493590de6865dae1d883','2021-03-01',1,'opening','hold@1','executed',NULL,'{"as_of": "2021-03-01", "cost": "1600.00", "data_ref": "bar:t:IE00B4L5Y983:2021-03-01", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "price_date": "2021-03-01", "quantity": "40", "value": "2000.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-03-01:2','19a6808ec475493590de6865dae1d883','2021-03-01',2,'opening','hold@1','executed',NULL,'{"as_of": "2021-03-01", "cost": "1000.00", "data_ref": "bar:t:STK:2021-03-01", "instrument_id": "STK", "price": "20.00000000", "price_date": "2021-03-01", "quantity": "100", "value": "2000.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-03-02:1','19a6808ec475493590de6865dae1d883','2021-03-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-03-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-03", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-04-02:1','19a6808ec475493590de6865dae1d883','2021-04-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-04-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-04", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-05-02:1','19a6808ec475493590de6865dae1d883','2021-05-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-05-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-05", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-06-02:1','19a6808ec475493590de6865dae1d883','2021-06-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-06-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-06", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-07-02:1','19a6808ec475493590de6865dae1d883','2021-07-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-07-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-07", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('19a6808ec475493590de6865dae1d883:2021-08-02:1','19a6808ec475493590de6865dae1d883','2021-08-02',1,'savings_plan','hold@1','executed',NULL,'{"amount": "100", "data_ref": "bar:t:IE00B4L5Y983:2021-08-02", "execution": "savings_plan", "fee": "0.00", "instrument_id": "IE00B4L5Y983", "month": "2021-08", "price": "50.00000000", "quantity": "2.000000", "rationale": "savings plan", "savings_plan_id": "1", "side": "buy", "value": "100.00"}',1);
INSERT INTO "decision" VALUES('f84ee222-f8ce-4d96-b760-31622bb5250d','c2376f66159741f397b46eb7cc136c89','2026-12-30',1,'concentration_proposal','advisory','proposed',NULL,'{"alternative": "do_nothing", "as_of": "2021-08-02", "key": "IE00B4L5Y983", "look_through": "not_looked_through", "name": "Synthetic IE00B4L5Y983", "not_looked_through": ["IE00B4L5Y983"], "redirect": {"moves": [], "reason": "no_other_plan"}, "sale": {"allowance_left": "0.00", "estimated": true, "fee": "1.00", "gain": "379.00", "instrument_id": "IE00B4L5Y983", "name": "Synthetic IE00B4L5Y983", "net": "1829.03", "price": "50.00000000", "price_date": "2021-08-02", "proceeds": "1900.00", "quantity": "38.000000000000", "tax": "69.97"}, "threshold": "0.20", "total": "4400.00", "value": "2400.00", "via": [], "weight": "0.545455"}',1);
INSERT INTO "decision" VALUES('435004fb-086b-4305-9bc2-0ce41e8dde58','c2376f66159741f397b46eb7cc136c89','2026-12-30',2,'concentration_proposal','advisory','proposed',NULL,'{"alternative": "do_nothing", "as_of": "2021-08-02", "key": "DE000SYNTH02", "look_through": null, "name": "Synthetic STK", "not_looked_through": ["IE00B4L5Y983"], "redirect": null, "sale": {"allowance_left": "0.00", "estimated": true, "fee": "1.00", "gain": "699.00", "instrument_id": "STK", "name": "Synthetic STK", "net": "1214.64", "price": "20.00000000", "price_date": "2021-08-02", "proceeds": "1400.00", "quantity": "70.000000000000", "tax": "184.36"}, "threshold": "0.20", "total": "4400.00", "value": "2000.00", "via": [], "weight": "0.454545"}',1);
CREATE TABLE decision_explanation (
        decision_id TEXT NOT NULL REFERENCES decision(id), model TEXT NOT NULL,
        prompt_version INTEGER NOT NULL, source TEXT NOT NULL, sentences TEXT NOT NULL,
        fallback_reason TEXT, violations TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (decision_id, model, prompt_version));
CREATE TABLE dividend_expectation (
            portfolio_id TEXT NOT NULL, key TEXT NOT NULL, instrument_id TEXT NOT NULL,
            due TEXT NOT NULL, gross TEXT NOT NULL, withholding TEXT NOT NULL,
            kapest TEXT NOT NULL, soli TEXT NOT NULL, kist TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'expected', booking_sequence INTEGER,
            resolved_at TEXT, unverified INTEGER NOT NULL DEFAULT 0,
            in_vorab INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (portfolio_id, key));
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
INSERT INTO "instrument" VALUES('IE00B4L5Y983','IE00B4L5Y983',NULL,'etf','EUR','equity',NULL);
INSERT INTO "instrument" VALUES('STK','DE000SYNTH02',NULL,'stock','EUR',NULL,NULL);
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
INSERT INTO "instruments" VALUES('STK','DE000SYNTH02','Synthetic STK','EUR','equity',NULL,NULL,NULL,0);
INSERT INTO "instruments" VALUES('IE00B4L5Y983','IE00B4L5Y983','Synthetic IE00B4L5Y983','EUR','etf','equity_fund',NULL,NULL,0);
CREATE TABLE ledger_cash (
        portfolio_id TEXT NOT NULL, currency TEXT NOT NULL, cents INTEGER NOT NULL,
        PRIMARY KEY (portfolio_id, currency));
INSERT INTO "ledger_cash" VALUES('c2376f66159741f397b46eb7cc136c89','EUR',14831);
INSERT INTO "ledger_cash" VALUES('19a6808ec475493590de6865dae1d883','EUR',40000);
CREATE TABLE ledger_event (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
        sequence INTEGER NOT NULL, event_time TEXT NOT NULL, type TEXT NOT NULL,
        causation_id TEXT, decision_id TEXT, data_ref TEXT, payload TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, sequence));
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',1,'2021-03-01T00:00:00.000000+00:00','TransferIn','opening_positions','c2376f66159741f397b46eb7cc136c89:2021-03-01:1','bar:t:IE00B4L5Y983:2021-03-01','{"acquired_on": "2019-01-01", "cost": {"amount": "1600.00", "currency": "EUR"}, "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "40", "tradable": true, "value": {"amount": "2000.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',2,'2021-03-01T00:00:00.000000+00:00','TransferIn','opening_positions','c2376f66159741f397b46eb7cc136c89:2021-03-01:2','bar:t:STK:2021-03-01','{"acquired_on": "2019-01-01", "cost": {"amount": "1000.00", "currency": "EUR"}, "instrument_id": "STK", "price": "20.00000000", "quantity": "100", "tradable": true, "value": {"amount": "2000.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',3,'2021-03-02T00:00:00.000000+00:00','Deposit','c2376f66159741f397b46eb7cc136c89:4',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}, "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',4,'2021-03-02T00:00:00.000000+00:00','Buy','real:savings_plan',NULL,NULL,'{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00", "quantity": "2", "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',5,'2021-04-02T00:00:00.000000+00:00','Deposit','c2376f66159741f397b46eb7cc136c89:6',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}, "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',6,'2021-04-02T00:00:00.000000+00:00','Buy','real:savings_plan',NULL,NULL,'{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00", "quantity": "2", "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',7,'2021-05-02T00:00:00.000000+00:00','Deposit','c2376f66159741f397b46eb7cc136c89:8',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}, "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',8,'2021-05-02T00:00:00.000000+00:00','Buy','real:savings_plan',NULL,NULL,'{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00", "quantity": "2", "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',9,'2021-06-02T00:00:00.000000+00:00','Deposit','c2376f66159741f397b46eb7cc136c89:10',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}, "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',10,'2021-06-02T00:00:00.000000+00:00','Buy','real:savings_plan',NULL,NULL,'{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00", "quantity": "2", "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',11,'2021-06-02T00:00:00.000000+00:00','DividendPaid',NULL,NULL,NULL,'{"gross": {"amount": "200.00", "currency": "EUR"}, "instrument_id": "STK", "net": {"amount": "200.00", "currency": "EUR"}, "source": "real", "withholding": {"amount": "0", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',12,'2021-06-02T00:00:00.000000+00:00','TaxPaid','c2376f66159741f397b46eb7cc136c89:11',NULL,NULL,'{"amount": {"amount": "49.00", "currency": "EUR"}, "kind": "kapest", "source": "real"}');
INSERT INTO "ledger_event" VALUES('c2376f66159741f397b46eb7cc136c89',13,'2021-06-02T00:00:00.000000+00:00','TaxPaid','c2376f66159741f397b46eb7cc136c89:11',NULL,NULL,'{"amount": {"amount": "2.69", "currency": "EUR"}, "kind": "soli", "source": "real"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',1,'2021-03-01T00:00:00.000000+00:00','TransferIn','opening_positions','19a6808ec475493590de6865dae1d883:2021-03-01:1','bar:t:IE00B4L5Y983:2021-03-01','{"acquired_on": "2019-01-01", "cost": {"amount": "1600.00", "currency": "EUR"}, "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "40", "tradable": true, "value": {"amount": "2000.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',2,'2021-03-01T00:00:00.000000+00:00','TransferIn','opening_positions','19a6808ec475493590de6865dae1d883:2021-03-01:2','bar:t:STK:2021-03-01','{"acquired_on": "2019-01-01", "cost": {"amount": "1000.00", "currency": "EUR"}, "instrument_id": "STK", "price": "20.00000000", "quantity": "100", "tradable": true, "value": {"amount": "2000.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',3,'2021-03-02T00:00:00.000000+00:00','Deposit','mirror:3',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',4,'2021-03-02T00:00:00.000000+00:00','Deposit','savings:1:2021-03',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',5,'2021-03-02T00:00:00.000000+00:00','Buy','savings:1:2021-03','19a6808ec475493590de6865dae1d883:2021-03-02:1','bar:t:IE00B4L5Y983:2021-03-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',6,'2021-04-02T00:00:00.000000+00:00','Deposit','mirror:5',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',7,'2021-04-02T00:00:00.000000+00:00','Deposit','savings:1:2021-04',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',8,'2021-04-02T00:00:00.000000+00:00','Buy','savings:1:2021-04','19a6808ec475493590de6865dae1d883:2021-04-02:1','bar:t:IE00B4L5Y983:2021-04-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',9,'2021-05-02T00:00:00.000000+00:00','Deposit','mirror:7',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',10,'2021-05-02T00:00:00.000000+00:00','Deposit','savings:1:2021-05',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',11,'2021-05-02T00:00:00.000000+00:00','Buy','savings:1:2021-05','19a6808ec475493590de6865dae1d883:2021-05-02:1','bar:t:IE00B4L5Y983:2021-05-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',12,'2021-06-02T00:00:00.000000+00:00','Deposit','mirror:9',NULL,NULL,'{"amount": {"amount": "100.00", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',13,'2021-06-02T00:00:00.000000+00:00','Deposit','savings:1:2021-06',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',14,'2021-06-02T00:00:00.000000+00:00','Buy','savings:1:2021-06','19a6808ec475493590de6865dae1d883:2021-06-02:1','bar:t:IE00B4L5Y983:2021-06-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',15,'2021-07-02T00:00:00.000000+00:00','Deposit','savings:1:2021-07',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',16,'2021-07-02T00:00:00.000000+00:00','Buy','savings:1:2021-07','19a6808ec475493590de6865dae1d883:2021-07-02:1','bar:t:IE00B4L5Y983:2021-07-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',17,'2021-08-02T00:00:00.000000+00:00','Deposit','savings:1:2021-08',NULL,NULL,'{"amount": {"amount": "100", "currency": "EUR"}}');
INSERT INTO "ledger_event" VALUES('19a6808ec475493590de6865dae1d883',18,'2021-08-02T00:00:00.000000+00:00','Buy','savings:1:2021-08','19a6808ec475493590de6865dae1d883:2021-08-02:1','bar:t:IE00B4L5Y983:2021-08-02','{"currency": "EUR", "instrument_id": "IE00B4L5Y983", "price": "50.00000000", "quantity": "2.000000"}');
CREATE TABLE ledger_lot (
        portfolio_id TEXT NOT NULL, lot_id INTEGER NOT NULL, instrument_id TEXT NOT NULL,
        acquired_at TEXT NOT NULL, quantity TEXT NOT NULL, cost_cents INTEGER NOT NULL,
        currency TEXT NOT NULL, PRIMARY KEY (portfolio_id, lot_id));
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',1,'IE00B4L5Y983','2019-01-01T00:00:00.000000+00:00','40',160000,'EUR');
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',2,'STK','2019-01-01T00:00:00.000000+00:00','100',100000,'EUR');
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',4,'IE00B4L5Y983','2021-03-02T00:00:00.000000+00:00','2',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',6,'IE00B4L5Y983','2021-04-02T00:00:00.000000+00:00','2',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',8,'IE00B4L5Y983','2021-05-02T00:00:00.000000+00:00','2',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('c2376f66159741f397b46eb7cc136c89',10,'IE00B4L5Y983','2021-06-02T00:00:00.000000+00:00','2',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',1,'IE00B4L5Y983','2019-01-01T00:00:00.000000+00:00','40',160000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',2,'STK','2019-01-01T00:00:00.000000+00:00','100',100000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',5,'IE00B4L5Y983','2021-03-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',8,'IE00B4L5Y983','2021-04-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',11,'IE00B4L5Y983','2021-05-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',14,'IE00B4L5Y983','2021-06-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',16,'IE00B4L5Y983','2021-07-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
INSERT INTO "ledger_lot" VALUES('19a6808ec475493590de6865dae1d883',18,'IE00B4L5Y983','2021-08-02T00:00:00.000000+00:00','2.000000',10000,'EUR');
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
        allow_negative_cash INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'simulation', archived INTEGER NOT NULL DEFAULT 0, auto_confirm_savings INTEGER NOT NULL DEFAULT 0);
INSERT INTO "portfolio" VALUES('c2376f66159741f397b46eb7cc136c89','Depot','EUR','2026-12-30T04:01:18.564163+00:00','2021-03-01','hold@1',0,'real',0,0);
INSERT INTO "portfolio" VALUES('19a6808ec475493590de6865dae1d883','Depot – Alternative: Depot beibehalten','EUR','2026-12-30T04:01:19.070418+00:00','2021-03-01','hold@1',0,'simulation',0,0);
CREATE TABLE portfolio_shadow (
            shadow_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
            alternative TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (source_id, alternative));
INSERT INTO "portfolio_shadow" VALUES('19a6808ec475493590de6865dae1d883','c2376f66159741f397b46eb7cc136c89','keep','2026-12-30T04:01:19.070418+00:00');
CREATE TABLE provider_errors (
	id INTEGER NOT NULL,
	provider VARCHAR NOT NULL,
	instrument_id VARCHAR,
	occurred_at VARCHAR NOT NULL,
	message_key VARCHAR NOT NULL,
	detail VARCHAR DEFAULT '' NOT NULL,
	PRIMARY KEY (id)
);
CREATE TABLE savings_expectation (
            portfolio_id TEXT NOT NULL, key TEXT NOT NULL, plan_id TEXT NOT NULL,
            instrument_id TEXT NOT NULL, due TEXT NOT NULL, amount TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'expected', booking_sequence INTEGER,
            resolved_at TEXT, unverified INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (portfolio_id, key));
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-03','1','IE00B4L5Y983','2021-03-02','100','confirmed',4,'2026-12-30T04:01:18.779737+00:00',0);
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-04','1','IE00B4L5Y983','2021-04-02','100','confirmed',6,'2026-12-30T04:01:18.845763+00:00',0);
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-05','1','IE00B4L5Y983','2021-05-02','100','confirmed',8,'2026-12-30T04:01:18.923751+00:00',0);
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-06','1','IE00B4L5Y983','2021-06-02','100','confirmed',10,'2026-12-30T04:01:18.995454+00:00',0);
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-07','1','IE00B4L5Y983','2021-07-02','100','expected',NULL,NULL,0);
INSERT INTO "savings_expectation" VALUES('c2376f66159741f397b46eb7cc136c89','savings:1:2021-08','1','IE00B4L5Y983','2021-08-02','100','expected',NULL,NULL,0);
CREATE TABLE savings_plan_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        plans TEXT NOT NULL, PRIMARY KEY (portfolio_id, version));
INSERT INTO "savings_plan_version" VALUES('c2376f66159741f397b46eb7cc136c89',1,'2021-03-01','2026-12-30T04:01:18.571320+00:00','initial','[{"amount": "100", "day": 2, "end": null, "id": "1", "instrument_id": "IE00B4L5Y983", "pause_end": null, "pause_start": null, "start": "2021-03"}]');
INSERT INTO "savings_plan_version" VALUES('19a6808ec475493590de6865dae1d883',1,'2021-03-01','2026-12-30T04:01:19.070418+00:00','initial','[{"amount": "100", "day": 2, "end": null, "id": "1", "instrument_id": "IE00B4L5Y983", "pause_end": null, "pause_start": null, "start": "2021-03"}]');
CREATE TABLE scheduler_run (
            id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL,
            started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}');
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO "setting" VALUES('language','"de"');
CREATE TABLE sim_portfolio (
        portfolio_id TEXT PRIMARY KEY REFERENCES portfolio(id),
        config TEXT NOT NULL, last_day TEXT);
INSERT INTO "sim_portfolio" VALUES('c2376f66159741f397b46eb7cc136c89','{"broker_profile":"neobroker","church_tax_rate":"0","dividend_mode":"reinvest","execution":"close","fee_profile":{"flat":"1.00","free_savings_plans":true,"is_example":true,"maximum":null,"minimum":"0","name":"Neobroker (example)","percent":"0","savings_plan_flat":"0","savings_plan_percent":"0"},"freistellungsauftrag_share":"0","instruments":["IE00B4L5Y983","STK"],"joint":false,"max_direct_stock_allocation":null,"max_monthly_turnover":null,"max_position_weight":null,"max_single_stock_weight":null,"min_cash_weight":null,"opening_positions":[{"acquired":"2019-01-01","avg_cost":"40","instrument_id":"IE00B4L5Y983","manual_price":null,"quantity":"40","tradable":true},{"acquired":"2019-01-01","avg_cost":"10","instrument_id":"STK","manual_price":null,"quantity":"100","tradable":true}],"reinvest_share":"1","savings_amount":"0","savings_day":1,"savings_plans":[{"amount":"100","day":2,"end":null,"id":"1","instrument_id":"IE00B4L5Y983","pause_end":null,"pause_start":null,"start":"2021-03"}],"start_capital":"0","start_date":"2021-03-01","strategy":{"kind":"hold"},"withdrawal":null,"split_rules_from":0,"credit_rules_from":"0001-01-01","late_actions_from":"0001-01-01","order_rules_from":"0001-01-01","split_totals_from":"0001-01-01","sale_rules_from":"0001-01-01"}','2021-08-02');
INSERT INTO "sim_portfolio" VALUES('19a6808ec475493590de6865dae1d883','{"broker_profile":"neobroker","church_tax_rate":"0","dividend_mode":"reinvest","execution":"close","fee_profile":{"flat":"1.00","free_savings_plans":true,"is_example":true,"maximum":null,"minimum":"0","name":"Neobroker (example)","percent":"0","savings_plan_flat":"0","savings_plan_percent":"0"},"freistellungsauftrag_share":"0","instruments":["IE00B4L5Y983","STK"],"joint":false,"max_direct_stock_allocation":null,"max_monthly_turnover":null,"max_position_weight":null,"max_single_stock_weight":null,"min_cash_weight":null,"opening_positions":[{"acquired":"2019-01-01","avg_cost":"40","instrument_id":"IE00B4L5Y983","manual_price":null,"quantity":"40","tradable":true},{"acquired":"2019-01-01","avg_cost":"10","instrument_id":"STK","manual_price":null,"quantity":"100","tradable":true}],"reinvest_share":"1","savings_amount":"0","savings_day":1,"savings_plans":[{"amount":"100","day":2,"end":null,"id":"1","instrument_id":"IE00B4L5Y983","pause_end":null,"pause_start":null,"start":"2021-03"}],"start_capital":"0","start_date":"2021-03-01","strategy":{"kind":"hold"},"withdrawal":null,"split_rules_from":0,"credit_rules_from":"0001-01-01","late_actions_from":"0001-01-01","order_rules_from":"0001-01-01","split_totals_from":"0001-01-01","sale_rules_from":"0001-01-01"}','2021-08-02');
CREATE TABLE sim_price_basis (
        portfolio_id TEXT NOT NULL REFERENCES sim_portfolio(portfolio_id),
        instrument_id TEXT NOT NULL, closes TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, instrument_id));
INSERT INTO "sim_price_basis" VALUES('c2376f66159741f397b46eb7cc136c89','IE00B4L5Y983','{"t|2021-03-01":[["","50.00000000"]],"t|2021-03-02":[["","50.00000000"]],"t|2021-04-02":[["","50.00000000"]],"t|2021-05-02":[["","50.00000000"]],"t|2021-06-02":[["","50.00000000"]],"t|2021-07-02":[["","50.00000000"]],"t|2021-08-02":[["","50.00000000"]]}');
INSERT INTO "sim_price_basis" VALUES('c2376f66159741f397b46eb7cc136c89','STK','{"t|2021-03-01":[["","20.00000000"]],"t|2021-03-02":[["","20.00000000"]],"t|2021-04-02":[["","20.00000000"]],"t|2021-05-02":[["","20.00000000"]],"t|2021-06-02":[["","20.00000000"]],"t|2021-07-02":[["","20.00000000"]],"t|2021-08-02":[["","20.00000000"]]}');
INSERT INTO "sim_price_basis" VALUES('19a6808ec475493590de6865dae1d883','IE00B4L5Y983','{"t|2021-03-01":[["","50.00000000"]],"t|2021-03-02":[["","50.00000000"]],"t|2021-04-02":[["","50.00000000"]],"t|2021-05-02":[["","50.00000000"]],"t|2021-06-02":[["","50.00000000"]],"t|2021-07-02":[["","50.00000000"]],"t|2021-08-02":[["","50.00000000"]]}');
INSERT INTO "sim_price_basis" VALUES('19a6808ec475493590de6865dae1d883','STK','{"t|2021-03-01":[["","20.00000000"]],"t|2021-03-02":[["","20.00000000"]],"t|2021-04-02":[["","20.00000000"]],"t|2021-05-02":[["","20.00000000"]],"t|2021-06-02":[["","20.00000000"]],"t|2021-07-02":[["","20.00000000"]],"t|2021-08-02":[["","20.00000000"]]}');
CREATE TABLE strategy_config_version (
        portfolio_id TEXT NOT NULL REFERENCES portfolio(id), version INTEGER NOT NULL,
        effective_from TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL,
        strategy TEXT NOT NULL, guardrails TEXT NOT NULL,
        PRIMARY KEY (portfolio_id, version));
INSERT INTO "strategy_config_version" VALUES('c2376f66159741f397b46eb7cc136c89',1,'2021-03-01','2026-12-30T04:01:18.567927+00:00','initial','{"kind": "hold"}','{"max_direct_stock_allocation": null, "max_monthly_turnover": null, "max_position_weight": null, "max_single_stock_weight": null, "min_cash_weight": null, "reinvest_min_amount": null}');
INSERT INTO "strategy_config_version" VALUES('19a6808ec475493590de6865dae1d883',1,'2021-03-01','2026-12-30T04:01:19.070418+00:00','initial','{"kind": "hold"}','{"max_direct_stock_allocation": null, "max_monthly_turnover": null, "max_position_weight": null, "max_single_stock_weight": null, "min_cash_weight": null, "reinvest_min_amount": null}');
CREATE TABLE valuation_snapshot (
        portfolio_id TEXT NOT NULL, day TEXT NOT NULL, cash_cents INTEGER NOT NULL,
        positions_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
        unpriced INTEGER NOT NULL, PRIMARY KEY (portfolio_id, day));
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-03-01',0,400000,400000,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-03-02',0,410000,410000,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-04-02',0,420000,420000,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-05-02',0,430000,430000,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-06-02',14831,440000,454831,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-07-02',14831,440000,454831,0);
INSERT INTO "valuation_snapshot" VALUES('c2376f66159741f397b46eb7cc136c89','2021-08-02',14831,440000,454831,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-03-01',0,400000,400000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-03-02',10000,410000,420000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-04-02',20000,420000,440000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-05-02',30000,430000,460000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-06-02',40000,440000,480000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-07-02',40000,450000,490000,0);
INSERT INTO "valuation_snapshot" VALUES('19a6808ec475493590de6865dae1d883','2021-08-02',40000,460000,500000,0);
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
