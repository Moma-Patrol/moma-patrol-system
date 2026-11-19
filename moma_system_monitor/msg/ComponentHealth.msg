string name

uint8 NOT_STARTED=0
uint8 STARTING=1
uint8 READY=2
uint8 HEALTHY=3
uint8 DEGRADED=4
uint8 STALE=5
uint8 FAILED=6

uint8 status
bool critical
string detail
string[] failed_checks
time last_update
float32 message_age
float32 observed_rate
string[] metadata
