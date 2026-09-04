package buffer

import (
	"context"
	"encoding/json"
	"fmt"
	"sync"
	"sync/atomic"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

// ──────────────────────────────────────────────────────────────
// genericEntry: a single submission carrying any business data
// ──────────────────────────────────────────────────────────────

type genericEntry struct {
	Data  interface{} // the typed payload (bars, weights, daily, etc.)
	Count int         // row count for this entry
}

// FlushFunc processes accumulated entries for a specific buffer key.
// Returns the total number of rows flushed.
type FlushFunc func(ctx context.Context, key string, entries []genericEntry) (int, error)

// ──────────────────────────────────────────────────────────────
// barsEntry: bars-specific payload (backward compatible)
// ──────────────────────────────────────────────────────────────

type barsEntry struct {
	Bars          []*model.StandardBar
	ExtJSON       json.RawMessage
	ExtensionKind string
	Query         *model.BarsQuery // captured for ext flush
}

// ──────────────────────────────────────────────────────────────
// genericBuffer: per-key channel + flush goroutine
// ──────────────────────────────────────────────────────────────

type genericBuffer struct {
	key       string // e.g. "bars_stock_zh_a_daily_nf" or "industry_weight_amazing_data_swhy_zh_a"
	category  string // business category: "bars", "industry_weight", "industry_daily", etc.
	ch        chan genericEntry
	flushFunc FlushFunc
	cfg       Config
	wg        sync.WaitGroup
	cancel    context.CancelFunc

	submitted    atomic.Int64
	flushed      atomic.Int64
	flushCnt     atomic.Int64
	pendingItems atomic.Int64
	pendingRows  atomic.Int64
	failedRows   atomic.Int64
	failedCnt    atomic.Int64

	failureMu         sync.RWMutex
	lastFailureAt     string
	lastFailureRows   int
	lastFailureItems  int
	lastFailureReason string
	lastFailureError  string
}

func newGenericBuffer(key, category string, flushFunc FlushFunc, cfg Config) *genericBuffer {
	ctx, cancel := context.WithCancel(context.Background())
	b := &genericBuffer{
		key:       key,
		category:  category,
		ch:        make(chan genericEntry, cfg.ChannelSize),
		flushFunc: flushFunc,
		cfg:       cfg,
		cancel:    cancel,
	}
	b.wg.Add(1)
	go b.loop(ctx)
	return b
}

func (b *genericBuffer) submit(e genericEntry) error {
	b.submitted.Add(int64(e.Count))
	b.pendingItems.Add(1)
	b.pendingRows.Add(int64(e.Count))
	select {
	case b.ch <- e:
		return nil
	default:
		b.submitted.Add(-int64(e.Count))
		b.pendingItems.Add(-1)
		b.pendingRows.Add(-int64(e.Count))
		return fmt.Errorf("write buffer channel full for key=%s (cap=%d)", b.key, b.cfg.ChannelSize)
	}
}

func (b *genericBuffer) loop(ctx context.Context) {
	defer b.wg.Done()
	ticker := time.NewTicker(b.cfg.FlushInterval)
	defer ticker.Stop()

	var pending []genericEntry

	flush := func(reason string) {
		if len(pending) == 0 {
			return
		}
		b.doFlush(pending, reason)
		pending = pending[:0]
	}

	for {
		select {
		case e, ok := <-b.ch:
			if !ok {
				flush("shutdown_drain")
				return
			}
			pending = append(pending, e)
			if b.pendingCount(pending) >= b.cfg.MaxBatchSize {
				flush("batch_full")
			}
		case <-ticker.C:
			flush("interval")
		case <-ctx.Done():
			for {
				select {
				case e, ok := <-b.ch:
					if !ok {
						flush("shutdown_final")
						return
					}
					pending = append(pending, e)
				default:
					flush("shutdown_ctx")
					return
				}
			}
		}
	}
}

func (b *genericBuffer) pendingCount(entries []genericEntry) int {
	n := 0
	for _, e := range entries {
		n += e.Count
	}
	return n
}

func (b *genericBuffer) doFlush(entries []genericEntry, reason string) {
	if len(entries) == 0 {
		return
	}

	ctx := context.Background()
	attemptedRows := b.pendingCount(entries)
	total, err := b.flushFunc(ctx, b.key, entries)
	b.pendingItems.Add(-int64(len(entries)))
	b.pendingRows.Add(-int64(attemptedRows))
	if err != nil {
		b.failedRows.Add(int64(attemptedRows))
		b.failedCnt.Add(1)
		b.failureMu.Lock()
		b.lastFailureAt = time.Now().UTC().Format(time.RFC3339)
		b.lastFailureRows = attemptedRows
		b.lastFailureItems = len(entries)
		b.lastFailureReason = reason
		b.lastFailureError = err.Error()
		b.failureMu.Unlock()
		logging.Errorf(ctx, "WriteBuffer flush failed table=%s data_type=%s rows=%d entries=%d reason=%s err=%v",
			b.key, b.category, attemptedRows, len(entries), reason, err)
		return
	}

	b.flushed.Add(int64(total))
	b.flushCnt.Add(1)

	logging.Infof(ctx, "WriteBuffer flushed key=%s rows=%d entries=%d reason=%s",
		b.key, total, len(entries), reason)
}

// ──────────────────────────────────────────────────────────────
// Config mirrors the YAML structure
// ──────────────────────────────────────────────────────────────

type Config struct {
	Enabled              bool
	MaxBatchSize         int
	FlushInterval        time.Duration
	DirectFlushThreshold int
	ChannelSize          int
	ShutdownTimeout      time.Duration
}

// ──────────────────────────────────────────────────────────────
// Stats for observability
// ──────────────────────────────────────────────────────────────

type BufferStats struct {
	Key               string `json:"key"`
	Category          string `json:"category"`
	SubmittedRows     int64  `json:"submitted_rows"`
	FlushedRows       int64  `json:"flushed_rows"`
	PendingItems      int64  `json:"pending_items"`
	PendingRows       int64  `json:"pending_rows"`
	FlushCount        int64  `json:"flush_count"`
	FailedRows        int64  `json:"failed_rows"`
	FailedFlushes     int64  `json:"failed_flushes"`
	LastFailureAt     string `json:"last_failure_at,omitempty"`
	LastFailureRows   int    `json:"last_failure_rows,omitempty"`
	LastFailureItems  int    `json:"last_failure_items,omitempty"`
	LastFailureReason string `json:"last_failure_reason,omitempty"`
	LastFailureError  string `json:"last_failure_error,omitempty"`
}

// ──────────────────────────────────────────────────────────────
// WriteBufferManager: lifecycle component
// ──────────────────────────────────────────────────────────────

type WriteBufferManager struct {
	*core.BaseComponent
	BarsDao               *dao.BarsDao               `infra:"dep:dao_bars"`
	TaxonomyDao           *dao.TaxonomyDao           `infra:"dep:dao_taxonomy"`
	FinancialStatementDao *dao.FinancialStatementDao `infra:"dep:dao_financial_stmt"`
	CorporateActionDao    *dao.CorporateActionDao    `infra:"dep:dao_corp_action"`
	EquityStructureDao    *dao.EquityStructureDao    `infra:"dep:dao_equity_structure"`

	mu      sync.RWMutex
	buffers map[string]*genericBuffer
	cfg     Config
}

func NewWriteBufferManager(cfg Config) *WriteBufferManager {
	if cfg.MaxBatchSize <= 0 {
		cfg.MaxBatchSize = 2000
	}
	if cfg.FlushInterval <= 0 {
		cfg.FlushInterval = 3 * time.Second
	}
	if cfg.DirectFlushThreshold <= 0 {
		cfg.DirectFlushThreshold = 500
	}
	if cfg.ChannelSize <= 0 {
		cfg.ChannelSize = 8192
	}
	if cfg.ShutdownTimeout <= 0 {
		cfg.ShutdownTimeout = 10 * time.Second
	}
	return &WriteBufferManager{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_WRITE_BUFFER, consts.COMPONENT_LOGGING),
		buffers:       make(map[string]*genericBuffer),
		cfg:           cfg,
	}
}

func (m *WriteBufferManager) Start(ctx context.Context) error {
	if !m.cfg.Enabled {
		logging.Info(ctx, "WriteBufferManager disabled, all writes go direct path")
	} else {
		logging.Infof(ctx, "WriteBufferManager started: max_batch=%d flush_interval=%s direct_threshold=%d",
			m.cfg.MaxBatchSize, m.cfg.FlushInterval, m.cfg.DirectFlushThreshold)
	}
	return m.BaseComponent.Start(ctx)
}

func (m *WriteBufferManager) Stop(ctx context.Context) error {
	m.mu.Lock()
	buffers := make([]*genericBuffer, 0, len(m.buffers))
	for _, b := range m.buffers {
		buffers = append(buffers, b)
	}
	m.mu.Unlock()

	for _, b := range buffers {
		b.cancel()
	}

	done := make(chan struct{})
	go func() {
		for _, b := range buffers {
			b.wg.Wait()
		}
		close(done)
	}()

	select {
	case <-done:
		logging.Infof(ctx, "WriteBufferManager: all %d buffers flushed on shutdown", len(buffers))
	case <-time.After(m.cfg.ShutdownTimeout):
		logging.Warnf(ctx, "WriteBufferManager: shutdown timeout after %s, some data may be lost", m.cfg.ShutdownTimeout)
	}

	return m.BaseComponent.Stop(ctx)
}

func (m *WriteBufferManager) IsEnabled() bool {
	return m.cfg.Enabled
}

func (m *WriteBufferManager) DirectFlushThreshold() int {
	return m.cfg.DirectFlushThreshold
}

// ──────────── Bars submit (backward compatible) ────────────

func (m *WriteBufferManager) Submit(q *model.BarsQuery, bars []*model.StandardBar, extJSON json.RawMessage, extensionKind string) error {
	key := "bars_" + dao.BarsTableName(q.AssetType, q.Market, q.Period, q.Adjust)
	buf := m.getOrCreate(key, "bars", m.barsFlushFunc())
	return buf.submit(genericEntry{
		Data: barsEntry{
			Bars:          bars,
			ExtJSON:       extJSON,
			ExtensionKind: extensionKind,
			Query:         q,
		},
		Count: len(bars),
	})
}

func (m *WriteBufferManager) barsFlushFunc() FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var allBars []*model.StandardBar
		var firstQuery *model.BarsQuery
		for _, e := range entries {
			be, ok := e.Data.(barsEntry)
			if !ok {
				continue
			}
			allBars = append(allBars, be.Bars...)
			if firstQuery == nil && be.Query != nil {
				qCopy := *be.Query
				firstQuery = &qCopy
			}
		}
		if len(allBars) == 0 {
			return 0, nil
		}
		if m.BarsDao == nil {
			return 0, fmt.Errorf("BarsDao is nil")
		}
		if err := m.BarsDao.BatchUpsert(ctx, firstQuery, allBars); err != nil {
			return 0, err
		}
		if err := m.flushBarsExt(ctx, entries, firstQuery); err != nil {
			return 0, err
		}
		return len(allBars), nil
	}
}

func (m *WriteBufferManager) flushBarsExt(ctx context.Context, entries []genericEntry, q *model.BarsQuery) error {
	type extGroup struct {
		extensionKind string
		data          []*model.BarsExtBaostock
	}
	groups := map[string]*extGroup{}

	for _, e := range entries {
		be, ok := e.Data.(barsEntry)
		if !ok || len(be.ExtJSON) == 0 || be.ExtensionKind == "" {
			continue
		}
		var ext []*model.BarsExtBaostock
		if err := json.Unmarshal(be.ExtJSON, &ext); err != nil {
			return fmt.Errorf("bars extension decode failed extension_kind=%s: %w", be.ExtensionKind, err)
		}
		g, ok := groups[be.ExtensionKind]
		if !ok {
			g = &extGroup{extensionKind: be.ExtensionKind}
			groups[be.ExtensionKind] = g
		}
		g.data = append(g.data, ext...)
	}

	if q == nil || m.BarsDao == nil {
		return nil
	}
	for _, g := range groups {
		if len(g.data) == 0 {
			continue
		}
		if err := m.BarsDao.BatchUpsertExt(ctx, g.extensionKind, q, g.data); err != nil {
			return fmt.Errorf("bars extension flush failed extension_kind=%s rows=%d: %w",
				g.extensionKind, len(g.data), err)
		}
	}
	return nil
}

// ──────────── Industry Weight submit ────────────

func (m *WriteBufferManager) SubmitIndustryWeights(source, taxonomy, market string, weights []*model.IndustryWeight) error {
	key := fmt.Sprintf("industry_weight_%s_%s_%s", source, taxonomy, market)
	buf := m.getOrCreate(key, "industry_weight", m.industryWeightsFlushFunc(source, taxonomy, market))
	return buf.submit(genericEntry{
		Data:  weights,
		Count: len(weights),
	})
}

func (m *WriteBufferManager) industryWeightsFlushFunc(source, taxonomy, market string) FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var all []*model.IndustryWeight
		for _, e := range entries {
			weights, ok := e.Data.([]*model.IndustryWeight)
			if !ok {
				continue
			}
			all = append(all, weights...)
		}
		if len(all) == 0 {
			return 0, nil
		}
		if m.TaxonomyDao == nil {
			return 0, fmt.Errorf("TaxonomyDao is nil")
		}
		if err := m.TaxonomyDao.BatchUpsertWeights(ctx, source, taxonomy, market, all); err != nil {
			return 0, err
		}
		return len(all), nil
	}
}

// ──────────── Industry Daily submit ────────────

func (m *WriteBufferManager) SubmitIndustryDaily(source, taxonomy, market string, daily []*model.IndustryDaily) error {
	key := fmt.Sprintf("industry_daily_%s_%s_%s", source, taxonomy, market)
	buf := m.getOrCreate(key, "industry_daily", m.industryDailyFlushFunc(source, taxonomy, market))
	return buf.submit(genericEntry{
		Data:  daily,
		Count: len(daily),
	})
}

func (m *WriteBufferManager) industryDailyFlushFunc(source, taxonomy, market string) FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var all []*model.IndustryDaily
		for _, e := range entries {
			daily, ok := e.Data.([]*model.IndustryDaily)
			if !ok {
				continue
			}
			all = append(all, daily...)
		}
		if len(all) == 0 {
			return 0, nil
		}
		if m.TaxonomyDao == nil {
			return 0, fmt.Errorf("TaxonomyDao is nil")
		}
		if err := m.TaxonomyDao.BatchUpsertIndustryDaily(ctx, source, taxonomy, market, all); err != nil {
			return 0, err
		}
		return len(all), nil
	}
}

// SubmitFinancialStatements enqueues an already validated financial-statement
// request. Its key is recovery metadata only: table, source and statement type.
// Row payloads are never copied into failure logs or stats.
func (m *WriteBufferManager) SubmitFinancialStatements(
	source, statementType string,
	statements []*model.FinancialStatement,
) error {
	key := fmt.Sprintf("ods.financial_statement:%s:%s", source, statementType)
	buf := m.getOrCreate(key, "financial_statement", m.financialStatementsFlushFunc())
	return buf.submit(genericEntry{
		Data:  statements,
		Count: len(statements),
	})
}

func (m *WriteBufferManager) financialStatementsFlushFunc() FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var all []*model.FinancialStatement
		for _, entry := range entries {
			statements, ok := entry.Data.([]*model.FinancialStatement)
			if !ok {
				continue
			}
			all = append(all, statements...)
		}
		if len(all) == 0 {
			return 0, nil
		}
		acceptedRows := len(all)
		all = dedupeFinancialStatements(all)
		if m.FinancialStatementDao == nil {
			return 0, fmt.Errorf("FinancialStatementDao is nil")
		}
		if err := m.FinancialStatementDao.BatchUpsert(ctx, all); err != nil {
			return 0, err
		}
		return acceptedRows, nil
	}
}

// SubmitCorporateActions enqueues corporate-action rows after request-boundary
// validation. The source/action key makes a failure directly replayable from
// the matching Artemis dividend or rights-issue task.
func (m *WriteBufferManager) SubmitCorporateActions(
	source, actionType string,
	actions []*model.CorporateAction,
) error {
	key := fmt.Sprintf("ods.corporate_action:%s:%s", source, actionType)
	buf := m.getOrCreate(key, "corporate_action", m.corporateActionsFlushFunc())
	return buf.submit(genericEntry{Data: actions, Count: len(actions)})
}

func (m *WriteBufferManager) corporateActionsFlushFunc() FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var all []*model.CorporateAction
		for _, entry := range entries {
			actions, ok := entry.Data.([]*model.CorporateAction)
			if ok {
				all = append(all, actions...)
			}
		}
		if len(all) == 0 {
			return 0, nil
		}
		acceptedRows := len(all)
		all = dedupeCorporateActions(all)
		if m.CorporateActionDao == nil {
			return 0, fmt.Errorf("CorporateActionDao is nil")
		}
		if err := m.CorporateActionDao.BatchUpsert(ctx, all); err != nil {
			return 0, err
		}
		return acceptedRows, nil
	}
}

// SubmitEquityStructures enqueues equity-structure rows after identity
// validation. Fan-out children share a source-specific single-table buffer.
func (m *WriteBufferManager) SubmitEquityStructures(
	source string,
	structures []*model.EquityStructure,
) error {
	key := fmt.Sprintf("ods.equity_structure:%s", source)
	buf := m.getOrCreate(key, "equity_structure", m.equityStructuresFlushFunc())
	return buf.submit(genericEntry{Data: structures, Count: len(structures)})
}

func (m *WriteBufferManager) equityStructuresFlushFunc() FlushFunc {
	return func(ctx context.Context, key string, entries []genericEntry) (int, error) {
		var all []*model.EquityStructure
		for _, entry := range entries {
			structures, ok := entry.Data.([]*model.EquityStructure)
			if ok {
				all = append(all, structures...)
			}
		}
		if len(all) == 0 {
			return 0, nil
		}
		acceptedRows := len(all)
		all = dedupeEquityStructures(all)
		if m.EquityStructureDao == nil {
			return 0, fmt.Errorf("EquityStructureDao is nil")
		}
		if err := m.EquityStructureDao.BatchUpsert(ctx, all); err != nil {
			return 0, err
		}
		return acceptedRows, nil
	}
}

type financialStatementKey struct {
	SecurityID      uint64
	Source          bizConsts.SourceCode
	StatementType   string
	ReportingPeriod string
	ReportType      string
	StatementCode   string
}

func dedupeFinancialStatements(rows []*model.FinancialStatement) []*model.FinancialStatement {
	return dedupeLastByKey(rows, func(row *model.FinancialStatement) financialStatementKey {
		return financialStatementKey{
			SecurityID:      row.SecurityID,
			Source:          row.Source,
			StatementType:   row.StatementType,
			ReportingPeriod: row.ReportingPeriod,
			ReportType:      row.ReportType,
			StatementCode:   row.StatementCode,
		}
	})
}

type corporateActionKey struct {
	SecurityID   uint64
	Source       bizConsts.SourceCode
	ActionType   string
	ReportPeriod string
	AnnDate      string
}

func dedupeCorporateActions(rows []*model.CorporateAction) []*model.CorporateAction {
	return dedupeLastByKey(rows, func(row *model.CorporateAction) corporateActionKey {
		return corporateActionKey{
			SecurityID:   row.SecurityID,
			Source:       row.Source,
			ActionType:   row.ActionType,
			ReportPeriod: row.ReportPeriod,
			AnnDate:      row.AnnDate,
		}
	})
}

type equityStructureKey struct {
	SecurityID uint64
	Source     bizConsts.SourceCode
	ChangeDate string
	AnnDate    string
}

func dedupeEquityStructures(rows []*model.EquityStructure) []*model.EquityStructure {
	return dedupeLastByKey(rows, func(row *model.EquityStructure) equityStructureKey {
		return equityStructureKey{
			SecurityID: row.SecurityID,
			Source:     row.Source,
			ChangeDate: row.ChangeDate,
			AnnDate:    row.AnnDate,
		}
	})
}

// dedupeLastByKey preserves the first key position while replacing its value
// with the last accepted row. This is equivalent to ordered individual
// upserts, while avoiding PostgreSQL's multi-affect ON CONFLICT error inside a
// coalesced INSERT statement.
func dedupeLastByKey[T any, K comparable](rows []T, key func(T) K) []T {
	result := make([]T, 0, len(rows))
	positions := make(map[K]int, len(rows))
	for _, row := range rows {
		rowKey := key(row)
		if position, exists := positions[rowKey]; exists {
			result[position] = row
			continue
		}
		positions[rowKey] = len(result)
		result = append(result, row)
	}
	return result
}

// ──────────── Generic helpers ────────────

func (m *WriteBufferManager) getOrCreate(key, category string, flushFunc FlushFunc) *genericBuffer {
	m.mu.RLock()
	b, ok := m.buffers[key]
	m.mu.RUnlock()
	if ok {
		return b
	}

	m.mu.Lock()
	defer m.mu.Unlock()
	if b, ok = m.buffers[key]; ok {
		return b
	}
	b = newGenericBuffer(key, category, flushFunc, m.cfg)
	m.buffers[key] = b
	return b
}

// Stats returns current metrics for all active buffers.
func (m *WriteBufferManager) Stats() []BufferStats {
	m.mu.RLock()
	defer m.mu.RUnlock()
	stats := make([]BufferStats, 0, len(m.buffers))
	for _, b := range m.buffers {
		b.failureMu.RLock()
		stats = append(stats, BufferStats{
			Key:               b.key,
			Category:          b.category,
			SubmittedRows:     b.submitted.Load(),
			FlushedRows:       b.flushed.Load(),
			PendingItems:      b.pendingItems.Load(),
			PendingRows:       b.pendingRows.Load(),
			FlushCount:        b.flushCnt.Load(),
			FailedRows:        b.failedRows.Load(),
			FailedFlushes:     b.failedCnt.Load(),
			LastFailureAt:     b.lastFailureAt,
			LastFailureRows:   b.lastFailureRows,
			LastFailureItems:  b.lastFailureItems,
			LastFailureReason: b.lastFailureReason,
			LastFailureError:  b.lastFailureError,
		})
		b.failureMu.RUnlock()
	}
	return stats
}
