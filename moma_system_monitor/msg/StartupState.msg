uint8 IDLE=0
uint8 STARTING=1
uint8 WAITING=2
uint8 READY=3
uint8 HEALTHY=4
uint8 DEGRADED=5
uint8 FAILED=6

uint8 status
uint32 stage_index
uint32 stage_total
string stage_id
string stage_name
float32 progress
time stage_started_at
string waiting_for
string error
