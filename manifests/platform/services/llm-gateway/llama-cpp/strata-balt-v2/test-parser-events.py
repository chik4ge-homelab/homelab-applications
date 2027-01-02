from serve import mistral5_dialect as m
tools=[{"name":"todo","parameters":{"type":"object"}}]
good='{"a":[{"x":1},{"x":2}]}'
broken='{"a":[{"x":1}},{"x":2}]}'
cut='{"a":[{"x":1}},{"x":'
for stream in (False,True):
 for size in (1,2,5,1024):
  for raw in (good,broken,cut):
   p=m.output_parser_class()(tools=tools,stream_tools=stream,declared_only=True)
   text="[TOOL_CALLS]todo[ARGS]"+raw
   ev=[]
   for i in range(0,len(text),size): ev.extend(p.feed(text[i:i+size]))
   ev.extend(p.finish("stop"))
   calls=[e for e in ev if e.kind=="tool_call"]
   if raw==cut:
    assert not calls and not any(e.kind in ("tool_start","tool_args") for e in ev),ev
   else:
    assert len(calls)==1 and calls[0].call.arguments=={"a":[{"x":1},{"x":2}]},ev
print("24 parser event checks passed")
