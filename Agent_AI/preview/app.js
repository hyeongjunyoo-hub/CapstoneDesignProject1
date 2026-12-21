const creatureMenu = document.querySelector('#creatures');
const image = document.querySelector('#specimen');
const choiceList = document.querySelector('#choices');
const angleButton = document.querySelector('#angle');
const pauseButton = document.querySelector('#pause');
const statusText = document.querySelector('#image-status');
const modeButtons = [...document.querySelectorAll('[data-mode]')];
let creatures = [];
let creatureIndex = 6;
let mode = 'looks';
let choiceIndex = 0;
let otherAngle = false;
let paused = false;

const descriptions = [
  '발광 유인구와 입, 눈의 특징을 살리고 몸통과 지느러미에 다른 무늬를 더했습니다.',
  '둥근 몸과 귀처럼 펼쳐지는 지느러미에 서로 다른 색의 흐름을 배치했습니다.',
  '길게 이어지는 몸과 넓은 막의 방향을 따라 무늬가 흐릅니다.',
  '우산의 윗면과 안쪽, 촉수의 결을 나누어 빛의 밀도를 달리했습니다.',
  '가슴과 등, 다리와 뒤쪽 지느러미를 구분하고 바닥을 걷는 움직임을 만들었습니다.',
  '부드러운 몸의 굴곡과 넓게 펼쳐진 부속지의 결을 구분해 표현했습니다.',
  '단단한 등껍질의 판 구조와 부드러운 살·막의 흐름을 각각 다르게 표현했습니다.',
  '양쪽 날개의 무늬를 맞추고 몸통과 날개 면의 구조를 살렸습니다.',
  '고래와 상어에서 영감을 받은 큰 몸에 아가미막, 가슴지느러미와 꼬리의 결을 더했습니다.',
];

function setImage(source, description) {
  statusText.textContent = '불러오는 중';
  image.alt = description;
  image.src = source;
}

image.addEventListener('load', () => { statusText.textContent = ''; });
image.addEventListener('error', () => { statusText.textContent = '이미지를 불러오지 못했습니다. 다른 보기를 선택해 주세요.'; });

function choose(index) {
  choiceIndex = index;
  paused = false;
  render();
}

function render() {
  const creature = creatures[creatureIndex];
  document.querySelector('#creature-name').textContent = creature.name;
  [...creatureMenu.children].forEach((button, index) => {
    button.setAttribute('aria-pressed', String(index === creatureIndex));
  });
  modeButtons.forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  });
  let choices;
  let current;
  let description;
  let label;
  let note;
  if (mode === 'looks') {
    choices = creature.looks;
    current = (otherAngle ? creature.otherLooks : creature.looks)[choiceIndex];
    description = descriptions[creatureIndex];
    label = 'PATTERN & COLOR';
    note = '각 생물의 형태와 부위를 바탕으로 제작한 네 가지 무늬입니다.';
  } else if (mode === 'regions') {
    choices = creature.regionViews;
    current = choices[choiceIndex];
    description = creature.regions;
    label = 'SURFACE REGIONS';
    note = '색으로 나뉜 영역은 서로 다른 무늬를 적용하는 제작 부위를 나타냅니다.';
  } else {
    choices = creature.motion;
    current = choices[choiceIndex];
    description = choiceIndex === 0 ? '생물의 형태에 맞춰 제작하거나 기존 에셋에서 이어받은 몸동작을 확인합니다.' : creature.route;
    label = 'MOTION STUDY';
    note = choiceIndex === 0 ? '다른 생물을 선택해 움직임을 비교해 보세요.' : '이 화면은 제작 당시 경로 미리보기입니다. 전시 기본 경로와 속도는 Unreal Engine에서 조절합니다.';
  }
  document.querySelector('#section-label').textContent = label;
  document.querySelector('#selection-name').textContent = current.name;
  document.querySelector('#description').textContent = description;
  document.querySelector('#note').textContent = note;
  document.querySelector('#stage-label').textContent = mode === 'looks' ? (otherAngle ? '다른 각도' : '기본 각도') : mode === 'regions' ? '색으로 구분한 제작 부위' : '애니메이션 미리보기';
  choiceList.replaceChildren();
  choices.forEach((item, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'choice';
    button.textContent = item.name;
    button.setAttribute('aria-pressed', String(index === choiceIndex));
    button.addEventListener('click', () => choose(index));
    choiceList.append(button);
  });
  angleButton.hidden = mode !== 'looks';
  angleButton.textContent = otherAngle ? '기본 각도 보기' : '다른 각도 보기';
  pauseButton.hidden = mode !== 'motion';
  pauseButton.textContent = '움직임 멈추기';
  setImage(current.src, creature.name + ' · ' + current.name);
}

modeButtons.forEach(button => {
  button.addEventListener('click', () => {
    mode = button.dataset.mode;
    choiceIndex = 0;
    otherAngle = false;
    paused = false;
    render();
  });
});
angleButton.addEventListener('click', () => { otherAngle = !otherAngle; render(); });
pauseButton.addEventListener('click', () => {
  if (paused) {
    paused = false;
    render();
    return;
  }
  const canvas = document.createElement('canvas');
  canvas.width = image.naturalWidth;
  canvas.height = image.naturalHeight;
  if (!canvas.width) return;
  canvas.getContext('2d').drawImage(image, 0, 0);
  image.src = canvas.toDataURL();
  paused = true;
  pauseButton.textContent = '움직임 다시 재생';
});

async function init() {
  try {
    const response = await fetch('creatures.json');
    if (!response.ok) throw new Error('Preview data unavailable');
    creatures = await response.json();
    creatures.forEach((creature, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'creature';
      button.setAttribute('aria-label', creature.name + ' 선택');
      const thumbnail = document.createElement('img');
      thumbnail.src = creature.looks[0].src;
      thumbnail.alt = '';
      thumbnail.loading = 'lazy';
      const name = document.createElement('span');
      name.textContent = creature.name.replace('Deep Creature ', 'Creature ');
      button.append(thumbnail, name);
      button.addEventListener('click', () => {
        creatureIndex = index;
        choiceIndex = 0;
        paused = false;
        render();
      });
      creatureMenu.append(button);
    });
    render();
  } catch (error) {
    statusText.textContent = '생물 자료를 불러오지 못했습니다. 페이지를 새로 열어 주세요.';
  }
}
init();
