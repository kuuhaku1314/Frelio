constexpr char shader[]=R"(
        Texture2D<uint> packedImage : register(t0);
        #if UV
        RWTexture2D<uint2> outputPlane : register(u0);
        #else
        RWTexture2D<uint> outputPlane : register(u0);
        #endif
        [numthreads(32,8,1)]
        void main(uint3 pos : SV_DispatchThreadID) {
            uint w,h;
            packedImage.GetDimensions(w,h);
            uint x=pos.x, y=pos.y;
            if (x >= w || y >= (UV?h/3:h*2/3)) return;
            uint word=packedImage[uint2(x,y+(UV?h*2/3:0))];
            #if B == 4
            outputPlane[uint2(x,y)] = uint2(word & 0xffff,word >> 16);
            #elif B == 2 && UV
            outputPlane[uint2(x*2,y)] = uint2(word & 0xff,(word >> 8) & 0xff);
            outputPlane[uint2(x*2+1,y)] = uint2((word >> 16) & 0xff,word >> 24);
            #elif B == 2
            outputPlane[uint2(x*2,y)] = word & 0xffff;
            outputPlane[uint2(x*2+1,y)] = word >> 16;
            #else
            [unroll] for (uint i=0;i<4;i++) outputPlane[uint2(x*4+i,y)] = (word >> (i*8)) & 0xff;
            #endif
        })";
