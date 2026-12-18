from pathlib import Path
import sys
import numpy as np
import gguf

source, dest = map(Path, sys.argv[1:3])
reader = gguf.GGUFReader(source, "r")
arch = reader.get_field("general.architecture").contents()
writer = gguf.GGUFWriter(dest, arch=arch, endianess=reader.endianess)
for field in reader.fields.values():
    if field.name == "general.architecture" or field.name.startswith("GGUF."):
        continue
    kind = field.types[0]
    sub = field.types[-1] if kind == gguf.GGUFValueType.ARRAY else None
    writer.add_key_value(field.name, field.contents(), kind, sub_type=sub)

converted = set()
for t in reader.tensors:
    shape = tuple(int(x) for x in reversed(t.shape))
    if t.tensor_type == gguf.GGMLQuantizationType.BF16 and len(shape) >= 2 and shape[-1] % 32 == 0:
        qshape = gguf.quant_shape_to_byte_shape(shape, gguf.GGMLQuantizationType.Q8_0)
        writer.add_tensor_info(t.name, qshape, np.dtype(np.uint8), int(np.prod(qshape)),
                               gguf.GGMLQuantizationType.Q8_0)
        converted.add(t.name)
    else:
        writer.add_tensor_info(t.name, t.data.shape, t.data.dtype, t.data.nbytes, t.tensor_type)
writer.write_header_to_file()
writer.write_kv_data_to_file()
writer.write_ti_data_to_file()
for t in reader.tensors:
    if t.name in converted:
        data = gguf.dequantize(t.data, t.tensor_type)
        result = gguf.quantize(data, gguf.GGMLQuantizationType.Q8_0)
        writer.write_tensor_data(result)
    else:
        writer.write_tensor_data(t.data, tensor_endianess=reader.endianess)
writer.close()
print("converted", len(converted), "of", len(reader.tensors), "bytes", dest.stat().st_size)
