import time
import struct
from datetime import datetime, timezone
from pymodbus.client import ModbusTcpClient
from services.timescale import TimescaleWrapper

# Configuration
PLC_IP = "192.168.1.10"
def poll_and_push():
    client_plc = ModbusTcpClient(PLC_IP, port=502)
    telemetry = TimescaleWrapper()

    print(f"Starting Modbus-to-TimescaleDB poller for {PLC_IP}...")
    
    while True:
        try:
            if not client_plc.is_socket_open():
                client_plc.connect()
            
            # Read Registers for Accumulator (417-418) and Annular (209-210)
            # We'll read from 200 to 420 in one go if possible, or two separate reads
            # To be safe, two separate reads
            
            # 1. Accumulator
            res_acc = client_plc.read_holding_registers(417, 2, slave=1)
            # 2. Annular
            res_ann = client_plc.read_holding_registers(209, 2, slave=1)
            
            if not res_acc.isError() and not res_ann.isError():
                # Acc: Register 417-418 | Order ABCD
                ba_acc = struct.pack(">H", res_acc.registers[0]) + struct.pack(">H", res_acc.registers[1])
                acc_val = struct.unpack(">f", ba_acc)[0]
                
                # Ann: Register 209-210 | Order ABCD
                ba_ann = struct.pack(">H", res_ann.registers[0]) + struct.pack(">H", res_ann.registers[1])
                ann_val = struct.unpack(">f", ba_ann)[0]
                
                telemetry.write_values(
                    "modbus",
                    datetime.now(timezone.utc),
                    {"AccumulatorPress": float(acc_val), "AnnularPressure": float(ann_val)},
                    {"device_name": "TWINSTOP", "device_type": "twinstop", "rig_id": "E-1400-1"},
                )
                # print(f"PUSHED: Accum={acc_val:.2f}, Ann={ann_val:.2f}")
            
        except Exception as e:
            print(f"POLLING ERROR: {e}")
            time.sleep(5) # Wait before retry
            
        time.sleep(1) # Poll interval

if __name__ == "__main__":
    poll_and_push()
