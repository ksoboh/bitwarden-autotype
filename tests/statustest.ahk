#NoEnv
; Self-check for local patch 8: the regex Bitwarden_Status() uses to pull the JSON out of CLI output
Check(In, Want)
{
	found := RegExMatch(In, "s)\{.*\}", out)
	return (found ? out : "") == Want
}
ok := Check("{""status"":""unlocked""}", "{""status"":""unlocked""}")
	&& Check("Unexpected warning`n{""a"":{""b"":1}}`n", "{""a"":{""b"":1}}")
	&& Check("Unable to reach server", "")
FileAppend % (ok ? "PASS" : "FAIL") "`n", *
ExitApp % ok ? 0 : 1
