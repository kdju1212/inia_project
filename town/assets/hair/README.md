# 머리 모델 파일

`town/engine/blender_scene.py`는 `<hair_style>.obj`가 여기 있으면 코드로 만든 머리 대신 이 모델을 쓴다.
OBJ는 이미 우리 둥근 원통 머리통(반지름 0.52, 높이 0.92) 크기에 맞춰 둔 것이다. 색은 plan.json의 `hair`로 입힌다.

| 파일 | 원본 | 라이선스 |
|---|---|---|
| `spiky.obj` | VRoid Project, `HairSample_Male` (VRoid Studio 0.14.0 샘플), [OpenGameArt: VRoid Studio CC0 models](https://opengameart.org/content/vroid-studio-cc0-models) | CC0 ([VRoid 안내](https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use)) |
| `bob.obj` | VRoid Project, `AvatarSample_D` 머리, [OpenGameArt: VRoid Studio CC0 models](https://opengameart.org/content/vroid-studio-cc0-models) | CC0 ([VRoid 안내](https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use)) |
| `slick.obj` | VRoid Project, `Sakurada Fumiriya` 머리, [OpenGameArt: VRoid Studio CC0 models](https://opengameart.org/content/vroid-studio-cc0-models) | CC0 ([VRoid 안내](https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use)) |
| `ponytail.obj` | VRoid Project, `AvatarSample_G` 머리, [OpenGameArt: VRoid Studio CC0 models](https://opengameart.org/content/vroid-studio-cc0-models) | CC0 ([VRoid 안내](https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use)) |
| `short.obj` | Micket, "Side parting hairstyle for male model", [OpenGameArt](https://opengameart.org/content/side-parting-hairstyle-for-male-model) | CC0 |
| `pigtails.obj` | VRoid Project, `HairSample_Female` 머리, [OpenGameArt: VRoid Studio CC0 models](https://opengameart.org/content/vroid-studio-cc0-models) | CC0 ([VRoid 안내](https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use)) |

원본의 머리 메시만 뽑아 얼굴 방향을 돌리고, 원본 머리통(타원체)에서 떨어진 거리를 같은 방향으로
우리 머리통 바깥에 다시 놓아 맞췄다. 다른 게임의 아이템은 쓰지 않는다.

`short.obj`는 `fit_micket.py`로 맞췄다 (원본 머리통을 타원체로 어림해 같은 방향, 같은 바깥 거리로 옮긴다):

```bash
blender -b --factory-startup -P town/assets/hair/fit_micket.py -- side_parting_hair.blend town/assets/hair/short.obj
```
