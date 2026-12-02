// Opt-in test shim for restricted CI where Node cannot enumerate network interfaces.
// The Worker test binds only to 127.0.0.1, so no network address discovery is needed.
import os from 'node:os';
import {syncBuiltinESMExports} from 'node:module';
const read=os.networkInterfaces;
os.networkInterfaces=()=>{try {return read();} catch (e) {
  if (e?.info?.syscall!=='uv_interface_addresses' && !String(e).includes('uv_interface_addresses')) throw e;
  return {lo:[{address:'127.0.0.1',family:'IPv4',internal:true,netmask:'255.0.0.0',mac:'00:00:00:00:00:00',cidr:'127.0.0.1/8'}]};
}};
syncBuiltinESMExports();
