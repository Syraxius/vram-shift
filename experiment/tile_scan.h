/* No toolkit runtime dependency. Each CTA covers up to 64 KiB. Each lane
 * reads consecutive stripes, including 1-3 trailing bytes. The two rolling
 * checksums mix position with data before summing across lanes. They are
 * NOT an equality proof. The separate OR is an exact zero test. */
static const char tile_ptx[] =
".version 7.0\n.target sm_70\n.address_size 64\n"
".visible .entry scan(.param .u64 data, .param .u64 size, .param .u64 output) {\n"
".reg .pred p; .reg .b32 tid,bid,x,y,z,w,a,b,c,i,t,s,u; .reg .b64 base,n,offset,q;\n"
".shared .align 4 .b8 buf[3072];\n"
"ld.param.u64 base,[data]; ld.param.u64 n,[size]; mov.u32 tid,%tid.x; mov.u32 bid,%ctaid.x;\n"
"mul.wide.u32 offset,bid,65536; add.u64 base,base,offset; sub.u64 n,n,offset;\n"
"min.u64 n,n,65536; cvt.u32.u64 s,n; shl.b32 i,tid,2;\n"
"add.u32 a,tid,1; mov.u32 b,2166136261; mov.u32 c,0;\n"
"L: setp.ge.u32 p,i,s; @p bra END;\n"
"cvt.u64.u32 offset,i; add.u64 q,base,offset; sub.u32 t,s,i;\n"
"setp.lt.u32 p,t,4; @p bra TAIL; ld.global.u32 w,[q]; bra MIX;\n"
"TAIL: ld.global.u8 w,[q]; setp.lt.u32 p,t,2; @p bra MIX;\n"
"ld.global.u8 u,[q+1]; shl.b32 u,u,8; or.b32 w,w,u; setp.lt.u32 p,t,3; @p bra MIX;\n"
"ld.global.u8 u,[q+2]; shl.b32 u,u,16; or.b32 w,w,u;\n"
"MIX: or.b32 c,c,w; xor.b32 a,a,w; mul.lo.u32 a,a,16777619;\n"
"shr.u32 u,a,15; xor.b32 a,a,u; add.u32 b,b,w; xor.b32 b,b,i;\n"
"mul.lo.u32 b,b,2246822519; shr.u32 u,b,13; xor.b32 b,b,u;\n"
"add.u32 i,i,1024; bra L;\n"
"END: mov.u32 t,buf; mad.lo.u32 t,tid,12,t; mov.u32 s,128;\n"
"REDUCE: st.shared.u32 [t],a; st.shared.u32 [t+4],b; st.shared.u32 [t+8],c;\n"
"bar.sync 0; setp.ge.u32 p,tid,s; @p bra NEXT; mad.lo.u32 u,s,12,t;\n"
"ld.shared.u32 x,[u]; ld.shared.u32 y,[u+4]; ld.shared.u32 z,[u+8];\n"
"add.u32 a,a,x; add.u32 b,b,y; or.b32 c,c,z;\n"
"NEXT: bar.sync 0; shr.u32 s,s,1; setp.ne.u32 p,s,0; @p bra REDUCE;\n"
"setp.ne.u32 p,tid,0; @p bra DONE; ld.param.u64 q,[output]; mul.wide.u32 offset,bid,12;\n"
"add.u64 q,q,offset; st.global.u32 [q],a; st.global.u32 [q+4],b; st.global.u32 [q+8],c;\n"
"DONE: ret; }\n";
