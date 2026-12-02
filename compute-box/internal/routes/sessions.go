package routes

import (
	"encoding/json"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
	"net/http"
)

func (d Deps) createSession(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Machine string             `json:"machine"`
		Input   json.RawMessage    `json:"input"`
		Batch   store.BatchOptions `json:"batch"`
	}
	if err := utils.ReadJSON(r, &body); err != nil {
		utils.WriteError(w, err)
		return
	}
	v, err := d.Jobs.CreateSession(r.Context(), userOf(r), r.PathValue("project"), r.PathValue("name"), body.Machine, body.Input, body.Batch)
	if err != nil {
		utils.WriteError(w, err)
		return
	}
	utils.WriteJSON(w, 201, v)
}

func (d Deps) getSession(w http.ResponseWriter, r *http.Request) {
	v, err := d.Store.GetSession(r.Context(), userOf(r), r.PathValue("id"))
	if err != nil {
		utils.WriteError(w, err)
		return
	}
	if v == nil {
		utils.WriteError(w, utils.NewError(404, "not_found", "unknown session"))
		return
	}
	utils.WriteJSON(w, 200, v)
}

func (d Deps) nextSession(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Retry bool `json:"retry"`
	}
	if err := utils.ReadJSON(r, &body); err != nil {
		utils.WriteError(w, err)
		return
	}
	j, err := d.Jobs.NextSession(r.Context(), userOf(r), r.PathValue("id"), body.Retry)
	if err != nil {
		utils.WriteError(w, err)
		return
	}
	utils.WriteJSON(w, 202, map[string]any{"job_id": j.ID, "status": j.Status, "partial_acknowledged": j.PartialAcknowledged})
}

func (d Deps) ackSession(w http.ResponseWriter, r *http.Request) {
	var body struct {
		JobID   string `json:"job_id"`
		Partial bool   `json:"partial"`
	}
	if err := utils.ReadJSON(r, &body); err != nil {
		utils.WriteError(w, err)
		return
	}
	var err error
	if body.Partial {
		err = d.Store.AcknowledgePartial(r.Context(), userOf(r), r.PathValue("id"), body.JobID)
	} else {
		err = d.Store.Acknowledge(r.Context(), userOf(r), r.PathValue("id"), body.JobID)
	}
	if err != nil {
		utils.WriteError(w, err)
		return
	}
	utils.WriteJSON(w, 200, map[string]bool{"acknowledged": true})
}
