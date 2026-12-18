import gguf,numpy as np,os
r=gguf.GGUFReader('/bench/text.gguf')
w=gguf.GGUFWriter('/bench/text-fixed.gguf',arch=r.get_field('general.architecture').contents(),endianess=r.endianess)
for f in r.fields.values():
    if f.name=='general.architecture' or f.name.startswith('GGUF.'):continue
    kind=f.types[0];w.add_key_value(f.name,f.contents(),kind,sub_type=f.types[-1] if kind==gguf.GGUFValueType.ARRAY else None)
w.data_alignment=int(r.alignment)
by_name={t.name:t for t in r.tensors}
fp8={t.name:t.name.removesuffix('.weight')+'.scale' for t in r.tensors if t.tensor_type==gguf.GGMLQuantizationType.F8_E4M3}
skip=set(fp8.values()); convert={}
for t in r.tensors:
    if t.name in skip:continue
    shape=tuple(int(x) for x in reversed(t.shape))
    if t.name in fp8 or (t.tensor_type==gguf.GGMLQuantizationType.BF16 and len(shape)==2 and t.name!='token_embd.weight'):
        qshape=gguf.quant_shape_to_byte_shape(shape,gguf.GGMLQuantizationType.Q8_0)
        w.add_tensor_info(t.name,qshape,np.dtype(np.uint8),int(np.prod(qshape)),gguf.GGMLQuantizationType.Q8_0)
        convert[t.name]='fp8' if t.name in fp8 else 'q8'
    elif t.tensor_type==gguf.GGMLQuantizationType.BF16 and len(shape)==1:
        w.add_tensor_info(t.name,shape,np.dtype(np.float32),int(np.prod(shape))*4);convert[t.name]='f32'
    else:w.add_tensor_info(t.name,t.data.shape,t.data.dtype,t.data.nbytes,t.tensor_type)
w.write_header_to_file();w.write_kv_data_to_file();w.write_ti_data_to_file()
for t in r.tensors:
    if t.name in skip:continue
    kind=convert.get(t.name)
    if kind:
        x=gguf.dequantize(t.data,t.tensor_type)
        if kind=='fp8':
            scale=by_name[fp8[t.name]].data.view(np.uint8)
            assert x.shape[:-1]==scale.shape[:-1] and x.shape[-1]==scale.shape[-1]*32,(t.name,x.shape,scale.shape)
            x=(x.reshape(*scale.shape,32)*np.exp2(scale.astype(np.float32)-127)[...,None]).reshape(x.shape)
        x=x.astype(np.float32) if kind=='f32' else gguf.quantize(x,gguf.GGMLQuantizationType.Q8_0)
        w.write_tensor_data(x)
    else:w.write_tensor_data(t.data,tensor_endianess=r.endianess)
w.close()
print('converted',len(convert),'bytes',os.path.getsize('/bench/text-fixed.gguf'),flush=True)
