// Measure one RGB frame tag in a test window. Do not store desktop images.
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>
#include <cstdio>
#include <cstdlib>
using Microsoft::WRL::ComPtr;
#define CHECK(call) do{ HRESULT hr=(call); if(FAILED(hr)){printf("error %x line %d\n",(unsigned)hr,__LINE__);return 2;} }while(0)
int main(int argc,char **argv){
 if(argc!=4) return 1;
 int x=atoi(argv[1]), y=atoi(argv[2]), ms=atoi(argv[3]);
 ComPtr<IDXGIFactory1> factory;
 CHECK(CreateDXGIFactory1(IID_PPV_ARGS(&factory)));
 ComPtr<IDXGIAdapter1> adapter;
 ComPtr<IDXGIOutput> output;
 DXGI_OUTPUT_DESC desc{};
 bool found=false;
 for(UINT i=0;!found && SUCCEEDED(factory->EnumAdapters1(i,&adapter));i++){
  for(UINT j=0;SUCCEEDED(adapter->EnumOutputs(j,&output));j++){
   output->GetDesc(&desc);
   if(desc.AttachedToDesktop && desc.DesktopCoordinates.left==0 && desc.DesktopCoordinates.top==0){found=true;break;}
  }
 }
 if(!found) return 3;
 ComPtr<ID3D11Device> device;
 ComPtr<ID3D11DeviceContext> ctx;
 CHECK(D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,0,nullptr,0,D3D11_SDK_VERSION,&device,nullptr,&ctx));
 ComPtr<IDXGIOutput1> out;
 CHECK(output.As(&out));
 ComPtr<IDXGIOutputDuplication> dup;
 CHECK(out->DuplicateOutput(device.Get(),&dup));
 D3D11_TEXTURE2D_DESC td{};
 td.Width=td.Height=td.MipLevels=td.ArraySize=td.SampleDesc.Count=1;
 td.Format=DXGI_FORMAT_B8G8R8A8_UNORM;
 td.Usage=D3D11_USAGE_STAGING; td.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
 ComPtr<ID3D11Texture2D> pixel;
 CHECK(device->CreateTexture2D(&td,nullptr,&pixel));
 D3D11_BOX box{(UINT)x,(UINT)y,0,(UINT)x+1,(UINT)y+1,1};
 LARGE_INTEGER freq;
 QueryPerformanceFrequency(&freq);
 auto end=GetTickCount64()+ms;
 while(GetTickCount64()<end){
  DXGI_OUTDUPL_FRAME_INFO frame{};
  ComPtr<IDXGIResource> desktop;
  HRESULT hr=dup->AcquireNextFrame(100,&frame,&desktop);
  if(hr==DXGI_ERROR_WAIT_TIMEOUT)continue;
  if(FAILED(hr))return 4;
  if(frame.LastPresentTime.QuadPart){
   ComPtr<ID3D11Texture2D> texture;
   CHECK(desktop.As(&texture));
   ctx->CopySubresourceRegion(pixel.Get(),0,0,0,0,texture.Get(),0,&box);
   D3D11_MAPPED_SUBRESOURCE mapped{};
   CHECK(ctx->Map(pixel.Get(),0,D3D11_MAP_READ,0,&mapped));
   auto b=(unsigned char*)mapped.pData;
   if(b[2]==93) printf("%.7f %d %u\n",double(frame.LastPresentTime.QuadPart)/freq.QuadPart,b[1]*256+b[0],frame.AccumulatedFrames);
   ctx->Unmap(pixel.Get(),0);
  }
  dup->ReleaseFrame();
 }
}
