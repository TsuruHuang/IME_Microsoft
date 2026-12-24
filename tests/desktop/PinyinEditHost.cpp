#include <Windows.h>
#include <richedit.h>
#include <msctf.h>
#include <fstream>
#include <string>

// Actual Windows RichEdit/TSF host for isolated synthetic application tests.
// Activates Microsoft Pinyin only for this synthetic test process.

static HWND edit;
static HFONT font;

LRESULT CALLBACK WindowProc(HWND window,UINT message,WPARAM w,LPARAM l) {
  switch(message) {
    case WM_CREATE:
      edit=CreateWindowExW(WS_EX_CLIENTEDGE,MSFTEDIT_CLASS,L"",
          WS_CHILD|WS_VISIBLE|WS_VSCROLL|ES_MULTILINE|ES_AUTOVSCROLL|ES_WANTRETURN,
          18,75,900,450,window,nullptr,GetModuleHandleW(nullptr),nullptr);
      font=CreateFontW(-28,0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
          OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Microsoft YaHei UI");
      SendMessageW(edit,WM_SETFONT,reinterpret_cast<WPARAM>(font),TRUE);
      SendMessageW(edit,EM_SETEDITSTYLE,SES_USECTF,SES_USECTF);
      SendMessageW(edit,EM_SETSEL,static_cast<WPARAM>(-1),-1);
      CreateWindowW(L"STATIC",L"Microsoft Pinyin · RichEdit / TSF 合成文本测试",
          WS_CHILD|WS_VISIBLE,18,24,650,40,window,nullptr,GetModuleHandleW(nullptr),nullptr);
      CreateWindowW(L"BUTTON",L"启用微软拼音",WS_CHILD|WS_VISIBLE|BS_PUSHBUTTON,
          700,22,245,36,window,reinterpret_cast<HMENU>(101),GetModuleHandleW(nullptr),nullptr);
      SetFocus(edit);return 0;
    case WM_COMMAND:
      if(LOWORD(w)==101) {
        ITfInputProcessorProfileMgr* profiles=nullptr;HRESULT result=E_FAIL;
        if(SUCCEEDED(CoCreateInstance(CLSID_TF_InputProcessorProfiles,nullptr,CLSCTX_INPROC_SERVER,IID_ITfInputProcessorProfileMgr,reinterpret_cast<void**>(&profiles)))) {
          const CLSID msClsid={0x81d4e9c9,0x1d3b,0x41bc,{0x9e,0x6c,0x4b,0x40,0xbf,0x79,0xe3,0x5e}};
          const GUID msProfile={0xfa550b04,0x5ad7,0x411f,{0xa5,0xac,0xca,0x03,0x8e,0xc5,0x15,0xd7}};
          result=profiles->ActivateProfile(TF_PROFILETYPE_INPUTPROCESSOR,0x804,msClsid,msProfile,nullptr,TF_IPPMF_FORPROCESS|TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE);
          profiles->Release();
        }
        SetWindowTextW(window,SUCCEEDED(result)?L"Microsoft Pinyin companion test":L"微软拼音输入测试 · 输入方案启用失败");
        SetFocus(edit);return 0;
      }
      break;
    case WM_SIZE:if(edit) MoveWindow(edit,18,75,LOWORD(l)-36,HIWORD(l)-95,TRUE);return 0;
    case WM_SETFOCUS:if(edit) SetFocus(edit);return 0;
    case WM_DESTROY:if(font) DeleteObject(font);PostQuitMessage(0);return 0;
  }
  return DefWindowProcW(window,message,w,l);
}
int WINAPI wWinMain(HINSTANCE app,HINSTANCE,PWSTR args,int) {
  if (wcscmp(args,L"--microsoft-pinyin") != 0) return 2;
  OleInitialize(nullptr);LoadLibraryW(L"Msftedit.dll");
  ITfThreadMgr* thread=nullptr;TfClientId client=TF_CLIENTID_NULL;
  if(SUCCEEDED(CoCreateInstance(CLSID_TF_ThreadMgr,nullptr,CLSCTX_INPROC_SERVER,IID_ITfThreadMgr,reinterpret_cast<void**>(&thread)))) thread->Activate(&client);
  WNDCLASSW cls={};cls.lpfnWndProc=WindowProc;cls.hInstance=app;cls.lpszClassName=L"PersonalSemanticTestHost";cls.hCursor=LoadCursor(nullptr,IDC_IBEAM);
  cls.hbrBackground=reinterpret_cast<HBRUSH>(COLOR_WINDOW+1);RegisterClassW(&cls);
  HWND window=CreateWindowW(cls.lpszClassName,L"微软拼音输入测试",WS_OVERLAPPEDWINDOW|WS_VISIBLE,
      CW_USEDEFAULT,CW_USEDEFAULT,1000,650,nullptr,nullptr,app,nullptr);
  if(!window) return 1;
  SendMessageW(window,WM_COMMAND,101,0);
  ITfKeystrokeMgr* keys=nullptr;
  if(thread) thread->QueryInterface(IID_ITfKeystrokeMgr,reinterpret_cast<void**>(&keys));
  MSG message;while(GetMessageW(&message,nullptr,0,0)>0){
    BOOL eaten=FALSE;
    if(keys && (message.message==WM_KEYDOWN || message.message==WM_SYSKEYDOWN) && SUCCEEDED(keys->TestKeyDown(message.wParam,message.lParam,&eaten)) && eaten) {
      keys->KeyDown(message.wParam,message.lParam,&eaten);if(eaten) continue;
    }
    if(keys && (message.message==WM_KEYUP || message.message==WM_SYSKEYUP) && SUCCEEDED(keys->TestKeyUp(message.wParam,message.lParam,&eaten)) && eaten) {
      keys->KeyUp(message.wParam,message.lParam,&eaten);if(eaten) continue;
    }
    TranslateMessage(&message);DispatchMessageW(&message);
  }
  if(keys) keys->Release();
  if(thread){thread->Deactivate();thread->Release();}OleUninitialize();return 0;
}
