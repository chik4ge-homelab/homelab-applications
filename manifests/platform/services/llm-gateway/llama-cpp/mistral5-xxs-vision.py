from pathlib import Path
import sys
import numpy as np
import gguf
source,dest=map(Path,sys.argv[1:3])
r=gguf.GGUFReader(source)
w=gguf.GGUFWriter(dest,arch=r.get_field("general.architecture").contents(),endianess=r.endianess)
for f in r.fields.values():
    if f.name=="general.architecture" or f.name.startswith("GGUF."):continue
    k=f.types[0];w.add_key_value(f.name,f.contents(),k,sub_type=f.types[-1] if k==gguf.GGUFValueType.ARRAY else None)
w.data_alignment=int(r.alignment)
converted={}
for t in r.tensors:
    shape=tuple(int(x) for x in reversed(t.shape))
    if t.tensor_type==gguf.GGMLQuantizationType.BF16 and len(shape)>=2 and shape[-1]%32==0:
        qs=gguf.quant_shape_to_byte_shape(shape,gguf.GGMLQuantizationType.Q8_0)
        w.add_tensor_info(t.name,qs,np.dtype(np.uint8),int(np.prod(qs)),gguf.GGMLQuantizationType.Q8_0);converted[t.name]='q8'
    elif t.tensor_type==gguf.GGMLQuantizationType.BF16:
        w.add_tensor_info(t.name,shape,np.dtype(np.float32),int(np.prod(shape))*4);converted[t.name]='f32'
    else:w.add_tensor_info(t.name,t.data.shape,t.data.dtype,t.data.nbytes,t.tensor_type)
w.write_header_to_file();w.write_kv_data_to_file();w.write_ti_data_to_file()
for t in r.tensors:
    kind=converted.get(t.name)
    if kind:
        x=gguf.dequantize(t.data,t.tensor_type)
        w.write_tensor_data(gguf.quantize(x,gguf.GGMLQuantizationType.Q8_0) if kind=='q8' else x.astype(np.float32))
    else:w.write_tensor_data(t.data,tensor_endianess=r.endianess)
w.close()
print('converted',len(converted),dest.stat().st_size,flush=True)
