package buffer

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

// ──────────────────────────────────────────────────────────────
// Tests
// ──────────────────────────────────────────────────────────────

func TestWriteBufferManager_Disabled(t *testing.T) {
	mgr := NewWriteBufferManager(Config{
		Enabled:              false,
		MaxBatchSize:         100,
		FlushInterval:        1 * time.Second,
		DirectFlushThreshold: 10,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	})

	if mgr.IsEnabled() {
		t.Error("expected buffer to be disabled")
	}
	if mgr.DirectFlushThreshold() != 10 {
		t.Errorf("expected threshold=10, got %d", mgr.DirectFlushThreshold())
	}
}

func TestWriteBufferManager_SubmitAndFlushOnInterval(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        200 * time.Millisecond,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)

	if err := mgr.Start(context.Background()); err != nil {
		t.Fatalf("start failed: %v", err)
	}

	q := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "nf"}
	bars := makeBars(5)
	err := mgr.Submit(q, bars, nil, "")
	if err != nil {
		t.Fatalf("submit failed: %v", err)
	}

	stats := mgr.Stats()
	if len(stats) != 1 {
		t.Fatalf("expected 1 buffer, got %d", len(stats))
	}
	if stats[0].SubmittedRows != 5 {
		t.Errorf("expected 5 submitted rows, got %d", stats[0].SubmittedRows)
	}
	if stats[0].Key != "bars_ods.bars_stock_zh_a_daily_nf" {
		t.Errorf("unexpected key: %s", stats[0].Key)
	}
	if stats[0].Category != "bars" {
		t.Errorf("expected category=bars, got %s", stats[0].Category)
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_FlushOnBatchFull(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         10,
		FlushInterval:        10 * time.Second,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	q := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "nf"}

	for i := 0; i < 3; i++ {
		_ = mgr.Submit(q, makeBars(5), nil, "")
	}

	time.Sleep(50 * time.Millisecond)

	stats := mgr.Stats()
	if len(stats) == 0 {
		t.Fatal("no buffers found")
	}
	if stats[0].SubmittedRows != 15 {
		t.Errorf("expected 15 submitted, got %d", stats[0].SubmittedRows)
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_ChannelFull(t *testing.T) {
	b := &genericBuffer{
		key:      "test_key",
		category: "bars",
		ch:       make(chan genericEntry, 2),
		cfg: Config{
			ChannelSize: 2,
		},
	}

	_ = b.submit(genericEntry{Count: 1})
	_ = b.submit(genericEntry{Count: 1})

	err := b.submit(genericEntry{Count: 1})
	if err == nil {
		t.Error("expected error when channel is full")
	}
}

func TestWriteBufferManager_ExtDataBundled(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        200 * time.Millisecond,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	q := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "nf"}
	bars := makeBars(3)
	ext := []*model.BarsExtBaostock{
		{SecurityID: 1, TradeDate: "2026-05-07", Turn: float64Ptr(1.23)},
		{SecurityID: 2, TradeDate: "2026-05-07", Turn: float64Ptr(2.34)},
	}
	extJSON, _ := json.Marshal(ext)

	err := mgr.Submit(q, bars, extJSON, "baostock")
	if err != nil {
		t.Fatalf("submit with ext failed: %v", err)
	}

	stats := mgr.Stats()
	if stats[0].SubmittedRows != 3 {
		t.Errorf("expected 3 submitted, got %d", stats[0].SubmittedRows)
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_MultipleKeys(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        1 * time.Second,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	q1 := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "nf"}
	q2 := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "hfq"}

	_ = mgr.Submit(q1, makeBars(3), nil, "")
	_ = mgr.Submit(q2, makeBars(7), nil, "")

	stats := mgr.Stats()
	if len(stats) != 2 {
		t.Fatalf("expected 2 buffers, got %d", len(stats))
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_IndustryWeightBuffer(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        200 * time.Millisecond,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	weights := makeIndustryWeights(5)
	err := mgr.SubmitIndustryWeights("amazing_data", "swhy", "zh_a", weights)
	if err != nil {
		t.Fatalf("submit industry weights failed: %v", err)
	}

	stats := mgr.Stats()
	if len(stats) != 1 {
		t.Fatalf("expected 1 buffer, got %d", len(stats))
	}
	if stats[0].Category != "industry_weight" {
		t.Errorf("expected category=industry_weight, got %s", stats[0].Category)
	}
	if stats[0].SubmittedRows != 5 {
		t.Errorf("expected 5 submitted, got %d", stats[0].SubmittedRows)
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_IndustryDailyBuffer(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        200 * time.Millisecond,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	daily := makeIndustryDaily(3)
	err := mgr.SubmitIndustryDaily("amazing_data", "swhy", "zh_a", daily)
	if err != nil {
		t.Fatalf("submit industry daily failed: %v", err)
	}

	stats := mgr.Stats()
	if len(stats) != 1 {
		t.Fatalf("expected 1 buffer, got %d", len(stats))
	}
	if stats[0].Category != "industry_daily" {
		t.Errorf("expected category=industry_daily, got %s", stats[0].Category)
	}

	_ = mgr.Stop(context.Background())
}

func TestWriteBufferManager_FinancialStatementBufferAndFailureStats(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        10 * time.Second,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	statements := makeFinancialStatements(5)
	err := mgr.SubmitFinancialStatements("amazing_data", "balance_sheet", statements)
	if err != nil {
		t.Fatalf("submit financial statements failed: %v", err)
	}
	_ = mgr.Stop(context.Background())

	stats := mgr.Stats()
	if len(stats) != 1 {
		t.Fatalf("expected 1 buffer, got %d", len(stats))
	}
	if stats[0].Key != "ods.financial_statement:amazing_data:balance_sheet" {
		t.Errorf("unexpected financial statement key: %s", stats[0].Key)
	}
	if stats[0].Category != "financial_statement" {
		t.Errorf("expected category=financial_statement, got %s", stats[0].Category)
	}
	if stats[0].SubmittedRows != 5 {
		t.Errorf("expected 5 submitted rows, got %d", stats[0].SubmittedRows)
	}
	// No DAO is injected in this unit test, so shutdown flush must be audited.
	if stats[0].FailedFlushes != 1 || stats[0].FailedRows != 5 {
		t.Errorf("expected one failed 5-row flush, got %+v", stats[0])
	}
	if stats[0].PendingItems != 0 || stats[0].PendingRows != 0 {
		t.Errorf("failed flush must leave no pending entries, got %+v", stats[0])
	}
	if stats[0].LastFailureAt == "" || stats[0].LastFailureRows != 5 ||
		stats[0].LastFailureItems != 1 || stats[0].LastFailureReason == "" ||
		stats[0].LastFailureError == "" {
		t.Errorf("failure metadata is incomplete: %+v", stats[0])
	}
}

func TestWriteBufferManager_MixedBuffers(t *testing.T) {
	cfg := Config{
		Enabled:              true,
		MaxBatchSize:         100,
		FlushInterval:        1 * time.Second,
		DirectFlushThreshold: 500,
		ChannelSize:          1024,
		ShutdownTimeout:      5 * time.Second,
	}
	mgr := NewWriteBufferManager(cfg)
	_ = mgr.Start(context.Background())

	q := &model.BarsQuery{AssetType: "stock", Market: "zh_a", Period: "daily", Adjust: "nf"}
	_ = mgr.Submit(q, makeBars(3), nil, "")
	_ = mgr.SubmitIndustryWeights("amazing_data", "swhy", "zh_a", makeIndustryWeights(5))
	_ = mgr.SubmitIndustryDaily("amazing_data", "swhy", "zh_a", makeIndustryDaily(2))
	_ = mgr.SubmitFinancialStatements("amazing_data", "income", makeFinancialStatements(4))
	_ = mgr.SubmitCorporateActions("amazing_data", "right_issue", makeCorporateActions(3))
	_ = mgr.SubmitEquityStructures("amazing_data", makeEquityStructures(6))

	stats := mgr.Stats()
	if len(stats) != 6 {
		t.Fatalf("expected 6 buffers, got %d", len(stats))
	}

	categories := map[string]bool{}
	for _, s := range stats {
		categories[s.Category] = true
	}
	if !categories["bars"] || !categories["industry_weight"] ||
		!categories["industry_daily"] || !categories["financial_statement"] ||
		!categories["corporate_action"] || !categories["equity_structure"] {
		t.Errorf("missing categories in stats: %+v", stats)
	}

	_ = mgr.Stop(context.Background())
}

func TestBufferedDatasetDedupeKeepsLastAcceptedRow(t *testing.T) {
	financialFirst := makeFinancialStatements(1)[0]
	financialLast := *financialFirst
	financialLast.SecurityName = "last"
	financialDistinct := *financialFirst
	financialDistinct.ReportingPeriod = "20240630"
	financial := dedupeFinancialStatements([]*model.FinancialStatement{
		financialFirst, &financialDistinct, &financialLast,
	})
	if len(financial) != 2 || financial[0].SecurityName != "last" {
		t.Fatalf("financial dedupe is not last-write-wins: %+v", financial)
	}

	corporateFirst := makeCorporateActions(1)[0]
	corporateLast := *corporateFirst
	corporateLast.ProgressCode = "4"
	corporate := dedupeCorporateActions([]*model.CorporateAction{corporateFirst, &corporateLast})
	if len(corporate) != 1 || corporate[0].ProgressCode != "4" {
		t.Fatalf("corporate action dedupe is not last-write-wins: %+v", corporate)
	}

	equityFirst := makeEquityStructures(1)[0]
	equityLast := *equityFirst
	equityLast.CurrentSign = 1
	equity := dedupeEquityStructures([]*model.EquityStructure{equityFirst, &equityLast})
	if len(equity) != 1 || equity[0].CurrentSign != 1 {
		t.Fatalf("equity structure dedupe is not last-write-wins: %+v", equity)
	}
}

// ──────────────────────────────────────────────────────────────
// Helpers
// ──────────────────────────────────────────────────────────────

func makeBars(n int) []*model.StandardBar {
	bars := make([]*model.StandardBar, n)
	for i := 0; i < n; i++ {
		bars[i] = &model.StandardBar{
			SecurityID: uint64(i + 1),
			TradeDate:  "2026-05-07",
			Open:       10.0,
			High:       11.0,
			Low:        9.0,
			Close:      10.5,
			Volume:     int64Ptr(10000),
		}
	}
	return bars
}

func float64Ptr(v float64) *float64 { return &v }
func int64Ptr(v int64) *int64       { return &v }

func makeIndustryWeights(n int) []*model.IndustryWeight {
	weights := make([]*model.IndustryWeight, n)
	for i := 0; i < n; i++ {
		weights[i] = &model.IndustryWeight{
			CategoryID: uint64(100 + i),
			SecurityID: uint64(200 + i),
			TradeDate:  "2026-05-07",
			Weight:     0.05,
			// Input-only natural keys (gorm:"-"); present as the controller would pass
			// them post-resolve for observability, but not persisted.
			IndexCode: "851426.SI",
			Symbol:    "000001",
		}
	}
	return weights
}

func makeIndustryDaily(n int) []*model.IndustryDaily {
	daily := make([]*model.IndustryDaily, n)
	for i := 0; i < n; i++ {
		daily[i] = &model.IndustryDaily{
			CategoryID: uint64(100 + i),
			TradeDate:  "2026-05-07",
			Open:       3000.0,
			Close:      3050.0,
			IndexCode:  "851426.SI", // input-only (gorm:"-")
		}
	}
	return daily
}

func makeFinancialStatements(n int) []*model.FinancialStatement {
	statements := make([]*model.FinancialStatement, n)
	for i := 0; i < n; i++ {
		statements[i] = &model.FinancialStatement{
			SecurityID:      uint64(i + 1),
			Source:          "amazing_data",
			StatementType:   "balance_sheet",
			ReportingPeriod: "20231231",
			ReportType:      "4",
			StatementCode:   "1",
			DataJSON:        json.RawMessage(`{"TOTAL_ASSETS":1}`),
		}
	}
	return statements
}

func makeCorporateActions(n int) []*model.CorporateAction {
	actions := make([]*model.CorporateAction, n)
	for i := range actions {
		actions[i] = &model.CorporateAction{
			SecurityID:   uint64(i + 1),
			Source:       "amazing_data",
			ActionType:   "right_issue",
			ReportPeriod: "2024",
			AnnDate:      "20240115",
			ProgressCode: "3",
		}
	}
	return actions
}

func makeEquityStructures(n int) []*model.EquityStructure {
	structures := make([]*model.EquityStructure, n)
	for i := range structures {
		structures[i] = &model.EquityStructure{
			SecurityID: uint64(i + 1),
			Source:     "amazing_data",
			ChangeDate: "20240115",
		}
	}
	return structures
}
