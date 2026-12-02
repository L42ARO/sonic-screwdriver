package jobs

import (
	"encoding/json"
	"github.com/L42ARO/sonic-screwdriver/compute-box/internal/store"
	"testing"
)

func TestExtractionRejectsKeyboardOutsideProjectWindow(t *testing.T) {
	programs := map[string]store.Program{"denta": {}}
	installed := map[string]store.InstalledProgram{"denta": {Executable: `C:\Python\python.exe`, WindowTitleContains: "DentaSoft"}}
	cases := []struct {
		raw     string
		allowed bool
	}{
		{`{"applications":[{"executable":"c:/python/python.exe","windows":[{"title":"DentaSoft Patient Manager","foreground":true}]}]}`, true},
		{`{"applications":[{"executable":"C:/Python/python.exe","windows":[{"title":"DentaSoft","foreground":false}]},{"executable":"terminal.exe","windows":[{"title":"Terminal","foreground":true}]}]}`, false},
		{`{"applications":[{"executable":"other.exe","windows":[{"title":"DentaSoft","foreground":true}]}]}`, false},
		{`{"applications":[{"executable":"C:/Python/python.exe","windows":[{"title":"Other script","foreground":true}]}]}`, false},
		{`{}`, false},
	}
	for _, c := range cases {
		if got := foregroundAllowed(json.RawMessage(c.raw), programs, installed); got != c.allowed {
			t.Fatalf("foreground allowed=%v: %s", got, c.raw)
		}
	}
}
