package service

import (
	"context"
	"errors"
	"time"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/consts"
	"github.com/grand-thief-cash/chaos/app/infra/go/application/core"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/consts"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/dao"
	"github.com/grand-thief-cash/chaos/app/projects/phoenixA/internal/model"
)

type CorporateActionService struct {
	*core.BaseComponent
	Dao     *dao.CorporateActionDao `infra:"dep:dao_corp_action"`
	Resolve *ResolveCache           `infra:"dep:svc_resolve_cache"`
}

func NewCorporateActionService() *CorporateActionService {
	return &CorporateActionService{
		BaseComponent: core.NewBaseComponent(bizConsts.COMP_SVC_CORP_ACTION, consts.COMPONENT_LOGGING),
	}
}

func (s *CorporateActionService) Start(ctx context.Context) error {
	if s.Dao == nil {
		return errors.New("dao_corp_action is nil")
	}
	if s.Resolve == nil {
		return errors.New("svc_resolve_cache is nil (required for Phase 3 orphan defense)")
	}
	return s.BaseComponent.Start(ctx)
}

func (s *CorporateActionService) Stop(ctx context.Context) error { return s.BaseComponent.Stop(ctx) }

func (s *CorporateActionService) ValidateBatchUpsert(ctx context.Context, list []*model.CorporateAction) error {
	if len(list) == 0 {
		return nil
	}
	ids := make([]uint64, 0, len(list))
	for _, item := range list {
		ids = append(ids, item.SecurityID)
	}
	if err := s.Resolve.ValidateSecurityIDsExist(ctx, ids); err != nil {
		return err
	}
	return nil
}

func (s *CorporateActionService) BatchUpsertValidated(ctx context.Context, list []*model.CorporateAction) error {
	if len(list) == 0 {
		return nil
	}
	logging.Infof(ctx, "CorporateActionService BatchUpsert count=%d", len(list))
	return s.Dao.BatchUpsert(ctx, list)
}

func (s *CorporateActionService) BatchUpsert(ctx context.Context, list []*model.CorporateAction) error {
	if err := s.ValidateBatchUpsert(ctx, list); err != nil {
		return err
	}
	return s.BatchUpsertValidated(ctx, list)
}

// Query is the legacy full-struct query path. New callers should use
// QueryFlat / QueryNested which go through the field dictionary.
func (s *CorporateActionService) Query(ctx context.Context, source string, f *model.CorporateActionFilters, page, pageSize int) ([]*model.CorporateAction, int64, error) {
	if page < 1 {
		page = 1
	}
	if pageSize < 1 {
		pageSize = 100
	}
	if pageSize > 1000 {
		pageSize = 1000
	}
	offset := (page - 1) * pageSize
	list, err := s.Dao.Query(ctx, source, f, pageSize, offset)
	if err != nil {
		return nil, 0, err
	}
	count, err := s.Dao.Count(ctx, source, f)
	if err != nil {
		return nil, 0, err
	}
	return list, count, nil
}

// QueryFlat runs a dictionary-resolved flat query against corporate_action.
func (s *CorporateActionService) QueryFlat(ctx context.Context, source string, f *model.CorporateActionFilters, requestedFields []string, page, pageSize int) (*model.FlatQueryResponse, error) {
	if page < 1 {
		page = 1
	}
	if pageSize < 1 {
		pageSize = 100
	}
	if pageSize > 1000 {
		pageSize = 1000
	}
	offset := (page - 1) * pageSize

	dataType := ""
	if f != nil {
		dataType = f.ActionType
	}
	resolved, unknown, err := s.Dao.ResolveQueryFields(ctx, source, dataType, requestedFields)
	if err != nil {
		return nil, err
	}
	if len(unknown) > 0 {
		return nil, &model.FieldResolutionError{
			Code:     "unknown_field",
			Dataset:  "corporate_action",
			DataType: dataType,
			Source:   source,
			Unknown:  unknown,
		}
	}

	rows, err := s.Dao.QueryFlat(ctx, source, f, resolved, pageSize, offset)
	if err != nil {
		return nil, err
	}
	count, err := s.Dao.Count(ctx, source, f)
	if err != nil {
		return nil, err
	}

	return &model.FlatQueryResponse{
		GeneratedAt: time.Now(),
		Dataset:     "corporate_action",
		Source:      source,
		DataType:    dataType,
		Rows:        flatRowsFromMaps(rows),
		Fields:      fieldMetasFromResolved(resolved),
		Total:       count,
		Page:        page,
		PageSize:    pageSize,
	}, nil
}

// QueryNested runs a dictionary-resolved nested query against corporate_action.
func (s *CorporateActionService) QueryNested(ctx context.Context, source string, f *model.CorporateActionFilters, requestedFields []string, page, pageSize int) (*model.NestedQueryResponse, error) {
	if page < 1 {
		page = 1
	}
	if pageSize < 1 {
		pageSize = 100
	}
	if pageSize > 1000 {
		pageSize = 1000
	}
	offset := (page - 1) * pageSize

	dataType := ""
	if f != nil {
		dataType = f.ActionType
	}
	resolved, unknown, err := s.Dao.ResolveQueryFields(ctx, source, dataType, requestedFields)
	if err != nil {
		return nil, err
	}
	if len(unknown) > 0 {
		return nil, &model.FieldResolutionError{
			Code:     "unknown_field",
			Dataset:  "corporate_action",
			DataType: dataType,
			Source:   source,
			Unknown:  unknown,
		}
	}

	rows, err := s.Dao.QueryNested(ctx, source, f, resolved, pageSize, offset)
	if err != nil {
		return nil, err
	}
	count, err := s.Dao.Count(ctx, source, f)
	if err != nil {
		return nil, err
	}

	return &model.NestedQueryResponse{
		GeneratedAt: time.Now(),
		Dataset:     "corporate_action",
		Source:      source,
		DataType:    dataType,
		Rows:        rows,
		Total:       count,
		Page:        page,
		PageSize:    pageSize,
	}, nil
}
