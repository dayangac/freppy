#define LED_RED 3
#define LED_GRN 5
#define OUT(p) pinMode((p), OUTPUT)
#define ON(p)  digitalWrite(p, HIGH)
#define RED_ON() ON(LED_RED)
int pins[]={6,7,8};int n=3;
void all(int v){for(int i=0;i<n;i++)digitalWrite(pins[i],v);}
void setup(){OUT(LED_RED);OUT(LED_GRN);for(int i=0;i<n;i++)OUT(pins[i]);pinMode(A2,INPUT);pinMode(PB2,INPUT);}
void loop(){RED_ON();all(1);all(0);if(digitalRead(A2))ON(LED_GRN);digitalRead(PB2);}
