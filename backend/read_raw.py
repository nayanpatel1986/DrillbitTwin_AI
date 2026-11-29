import struct
import sys
from pymodbus.client import ModbusTcpClient

client = ModbusTcpClient('10.1.0.191', port=502)
if client.connect():
    print("Connected to PLC!")
    for addr in [2300, 2302, 2304, 1066, 2318]:
        res = client.read_holding_registers(addr, count=2)
        if not res.isError():
            regs = res.registers
            print(f"Address {addr}: raw={regs}")
            try:
                # ABCD
                b_abcd = struct.pack('>H', regs[0]) + struct.pack('>H', regs[1])
                f_abcd = struct.unpack('>f', b_abcd)[0]
                # CDAB
                b_cdab = struct.pack('>H', regs[1]) + struct.pack('>H', regs[0])
                f_cdab = struct.unpack('>f', b_cdab)[0]
                
                # Re-interpret as 16-bit or 32-bit int
                i_32 = struct.unpack('>i', b_abcd)[0]
                
                print(f"  Float ABCD: {f_abcd}")
                print(f"  Float CDAB: {f_cdab}")
                print(f"  Int32: {i_32}")
                print(f"  Int16[0]: {regs[0]}, Int16[1]: {regs[1]}")
            except Exception as e:
                print(f"  Decode Error: {e}")
        else:
            print(f"Address {addr}: Error: {res}")
    client.close()
else:
    print("Failed to connect!")
