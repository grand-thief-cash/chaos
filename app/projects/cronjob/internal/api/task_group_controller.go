package api

import (
	"encoding/json"
	"fmt"
	"net/http"

	"github.com/grand-thief-cash/chaos/app/infra/go/application/components/logging"
	bizConsts "github.com/grand-thief-cash/chaos/app/projects/cronjob/internal/consts"
)

func (tmc *TaskMgmtController) batchDisable(w http.ResponseWriter, r *http.Request) {
	var req struct {
		IDs []int64 `json:"ids"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	if len(req.IDs) == 0 {
		writeErr(w, 400, "ids cannot be empty; batch disable only operates on selected tasks")
		return
	}
	updated, err := tmc.TaskSvc.UpdateStatuses(
		r.Context(), req.IDs, bizConsts.DISABLED,
	)
	if err != nil {
		logging.Error(r.Context(), fmt.Sprintf("batchDisable failed: %v", err))
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{
		"action":       "disable",
		"total":        len(req.IDs),
		"success":      updated,
		"failed":       0,
		"failed_items": []any{},
	})
}

func (tmc *TaskMgmtController) createTaskGroup(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Name    string  `json:"name"`
		TaskIDs []int64 `json:"task_ids"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	group, err := tmc.TaskSvc.CreateTaskGroup(
		r.Context(), req.Name, req.TaskIDs,
	)
	if err != nil {
		writeErr(w, 400, err.Error())
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusCreated)
	writeJSON(w, group)
}

func (tmc *TaskMgmtController) listTaskGroups(w http.ResponseWriter, r *http.Request) {
	groups, err := tmc.TaskSvc.ListTaskGroups(r.Context())
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{"items": groups, "total": len(groups)})
}

func (tmc *TaskMgmtController) getTaskGroup(w http.ResponseWriter, r *http.Request, id int64) {
	group, err := tmc.TaskSvc.GetTaskGroup(r.Context(), id)
	if err != nil {
		writeErr(w, 404, err.Error())
		return
	}
	writeJSON(w, group)
}

func (tmc *TaskMgmtController) deleteTaskGroup(w http.ResponseWriter, r *http.Request, id int64) {
	if err := tmc.TaskSvc.DeleteTaskGroup(r.Context(), id); err != nil {
		writeErr(w, 404, err.Error())
		return
	}
	writeJSON(w, map[string]any{"deleted": true})
}

func (tmc *TaskMgmtController) updateTaskGroupStatus(
	w http.ResponseWriter,
	r *http.Request,
	id int64,
	status bizConsts.TaskStatus,
) {
	updated, err := tmc.TaskSvc.UpdateTaskGroupStatus(r.Context(), id, status)
	if err != nil {
		writeErr(w, 500, err.Error())
		return
	}
	writeJSON(w, map[string]any{
		"group_id": id,
		"action": map[bizConsts.TaskStatus]string{
			bizConsts.ENABLED:  "enable",
			bizConsts.DISABLED: "disable",
		}[status],
		"updated": updated,
	})
}
