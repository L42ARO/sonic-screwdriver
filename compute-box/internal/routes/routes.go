// Package routes maps HTTP requests to the compute-box services.
package routes

import (
	"log"
	"net/http"
	"time"

	"github.com/L42ARO/sonic-screwdriver/compute-box/ext"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/budget"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/hub"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/services/jobs"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/utils"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/web"
)

// Deps are the services the handlers use.
type Deps struct {
	Store      *store.Store
	Hub        *hub.Hub
	Jobs       *jobs.Service
	Ledger     *budget.Ledger
	ScreensDir string
	// SignIn decides how people sign in to the dashboard (default: OwnerLink).
	SignIn ext.SignIn
	// Extra, if set, registers additional handlers after the built-in ones.
	Extra func(mux *http.ServeMux)
}

// New returns the compute-box's HTTP handler.
func New(d Deps) http.Handler {
	mux := http.NewServeMux()
	// The logo: one file used by every page and as the favicon. Public, for the sign-in page.
	mux.HandleFunc("GET /logo.svg", web.Asset("logo.svg", "image/svg+xml"))
	mux.HandleFunc("GET /favicon.svg", web.Asset("logo.svg", "image/svg+xml"))
	mux.HandleFunc("GET /favicon.ico", web.Asset("favicon.ico", "image/x-icon"))
	mux.HandleFunc("GET /apple-touch-icon.png", web.Asset("apple-touch-icon.png", "image/png"))
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		utils.WriteJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})

	if d.SignIn == nil {
		d.SignIn = OwnerLink{Store: d.Store}
	}

	// Caller API: API key
	mux.HandleFunc("PUT /v1/projects/{project}/programs", d.api(d.projectPrograms))
	mux.HandleFunc("GET /v1/projects/{project}/programs", d.api(d.projectPrograms))
	mux.HandleFunc("PUT /v1/machines/{machine}/programs", d.api(d.machinePrograms))
	mux.HandleFunc("GET /v1/machines/{machine}/programs", d.api(d.machinePrograms))
	mux.HandleFunc("PUT /v1/projects/{project}/operations", d.api(d.syncOperations))
	mux.HandleFunc("GET /v1/projects/{project}/operations", d.api(d.listOperations))
	mux.HandleFunc("POST /v1/projects/{project}/operations/{name}/jobs", d.api(d.createJob))
	mux.HandleFunc("GET /v1/jobs/{id}", d.api(d.getJob))
	mux.HandleFunc("GET /v1/jobs/{id}/events", d.api(d.jobEvents))
	mux.HandleFunc("POST /v1/projects/{project}/operations/{name}/sessions", d.api(d.createSession))
	mux.HandleFunc("GET /v1/sessions/{id}", d.api(d.getSession))
	mux.HandleFunc("POST /v1/sessions/{id}/next", d.api(d.nextSession))
	mux.HandleFunc("POST /v1/sessions/{id}/ack", d.api(d.ackSession))
	mux.HandleFunc("GET /v1/machines", d.api(d.listMachines))
	mux.HandleFunc("GET /v1/usage", d.api(d.usage))

	// Local-agents: machine token, checked in the hello message
	mux.HandleFunc("GET /v1/agent", d.Hub.ServeAgent)

	// Dashboard: signed-in browser
	d.SignIn.Mount(mux, accounts{d.Store})
	mux.HandleFunc("POST /logout", d.dashboard(d.logout))
	mux.HandleFunc("GET /{$}", d.dashboard(d.viewerHome))
	mux.HandleFunc("GET /jobs", d.dashboard(d.viewerJobs))
	mux.HandleFunc("GET /jobs/{id}", d.dashboard(d.viewerJob))
	mux.HandleFunc("GET /playground", d.dashboard(d.playground))
	mux.HandleFunc("GET /projects", d.dashboard(d.viewerProjects))
	mux.HandleFunc("GET /projects/{name}", d.dashboard(d.viewerProject))
	mux.HandleFunc("GET /machines", d.dashboard(d.viewerMachines))
	mux.HandleFunc("GET /keys", d.dashboard(d.viewerKeys))
	mux.HandleFunc("POST /dashboard/demo", d.dashboard(d.installDemo))
	mux.HandleFunc("POST /dashboard/playground/run", d.dashboard(d.playgroundRun))
	mux.HandleFunc("GET /screens/{job}/{file}", d.dashboard(d.screenshot))
	mux.HandleFunc("POST /dashboard/machines", d.dashboard(d.addMachine))
	mux.HandleFunc("POST /dashboard/machines/{machine}/token", d.dashboard(d.regenerateMachineToken))
	mux.HandleFunc("POST /dashboard/machines/{machine}/remove", d.dashboard(d.removeMachine))
	mux.HandleFunc("POST /dashboard/keys", d.dashboard(d.createAPIKey))
	mux.HandleFunc("POST /dashboard/keys/{id}/revoke", d.dashboard(d.revokeAPIKey))
	if d.ownerSignIn() {
		mux.HandleFunc("GET /settings", d.dashboard(d.viewerSettings))
		mux.HandleFunc("POST /dashboard/password", d.dashboard(d.setPassword))
	}

	if d.Extra != nil {
		d.Extra(mux)
	}
	return logRequests(mux)
}

// ownerSignIn reports whether the built-in owner sign-in (link or password) is in use,
// rather than one supplied by an embedding program.
func (d Deps) ownerSignIn() bool {
	_, ok := d.SignIn.(OwnerLink)
	return ok
}

func logRequests(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		next.ServeHTTP(w, r)
		if r.URL.Path != "/v1/agent" && r.URL.Path[:min(len(r.URL.Path), 9)] != "/screens/" {
			log.Printf("http: %s %s (%s)", r.Method, r.URL.Path, time.Since(start).Round(time.Millisecond))
		}
	})
}
