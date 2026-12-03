#property strict
#property version "1.04"
#include <Trade/Trade.mqh>

input string BridgeOrigin = "";
input string BridgeSigningKey = "";
input bool   EnableDemoCommands = false;
input bool   LoopbackSmokeTest = false;
input bool   LocalFileTransport = false;
input int    PollEverySeconds = 15;

const ulong Magic = 87153301;
const string Endpoint = "/bridge/v1/poll";
const string LocalKeyFile = "GoldAI-local.key";
const string LocalRequest = "GoldAI-local.request";
const string LocalReply = "GoldAI-local.reply";
const string LocalQuote = "GoldAI-local.quote";
CTrade trade;
string signingKey = "";
string pendingNonce = "";
ulong lastLocalPulse = 0;
datetime lastArchive = 0;
datetime archiveOffered = 0;
int archiveTurn = 0;
// One archive per cycle, rotating: every timeframe the operator can backtest keeps growing.
const ENUM_TIMEFRAMES ArchivePeriods[3] = {PERIOD_M15, PERIOD_M5, PERIOD_M1};
const string ArchiveFields[3] = {"history_m15", "history_m5", "history_m1"};
const int CalendarFullRefreshSeconds = 60;
const int CalendarRetrySeconds = 5;
string calendarCache = "";
ulong calendarNextBuild = 0;
ulong lastQuotePulse = 0;
long previousQuoteTime = 0;
double previousBid = 0;
double previousAsk = 0;
string ackId = "";
string ackStatus = "";
uint ackCode = 0;

bool DemoAccount()
{
   string broker = AccountInfoString(ACCOUNT_COMPANY) + " " + AccountInfoString(ACCOUNT_SERVER);
   StringToUpper(broker);
   return StringFind(broker, "EXNESS") >= 0 && AccountInfoString(ACCOUNT_CURRENCY) == "USD" &&
          AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO;
}

bool DemoPermission()
{
   return DemoAccount() && EnableDemoCommands && TerminalInfoInteger(TERMINAL_CONNECTED) &&
          TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED) &&
          AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) && AccountInfoInteger(ACCOUNT_TRADE_EXPERT);
}

bool HedgeAccount()
{
   return AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING;
}

string PositionCommand()
{
   string comment = PositionGetString(POSITION_COMMENT);
   if(StringLen(comment) != 26 || StringSubstr(comment, 0, 2) != "GA")
      return "";
   string id = StringSubstr(comment, 2);
   for(int i = 0; i < 24; ++i)
   {
      ushort c = StringGetCharacter(id, i);
      if(!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f'))
         return "";
   }
   return id;
}

int OnInit()
{
   string symbol = _Symbol;
   StringToUpper(symbol);
   signingKey = BridgeSigningKey;
   if(LocalFileTransport)
   {
      int keyFile = FileOpen(LocalKeyFile, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON, 0, CP_UTF8);
      if(keyFile == INVALID_HANDLE)
         return INIT_FAILED;
      signingKey = FileReadString(keyFile);
      FileClose(keyFile);
   }
   if((symbol != "XAUUSD" && symbol != "XAUUSDM" && symbol != "XAUUSDC" &&
       symbol != "XAUUSDR" && symbol != "XAUUSDZ") ||
      StringLen(signingKey) < 32 || StringLen(signingKey) > 64 ||
      (!LocalFileTransport && StringFind(BridgeOrigin, "https://") != 0 &&
       !(LoopbackSmokeTest && StringFind(BridgeOrigin, "http://127.0.0.1:") == 0)) ||
      PollEverySeconds < (LocalFileTransport ? 2 : 5) || PollEverySeconds > 30 || MQLInfoInteger(MQL_TESTER))
      return INIT_PARAMETERS_INCORRECT;
   trade.SetExpertMagicNumber(Magic);
   trade.SetTypeFillingBySymbol(_Symbol);
   Print("Gold AI bridge initialized on ", _Symbol, " using ",
         LocalFileTransport ? "authenticated local relay" : "HTTPS transport");
   bool timer = LocalFileTransport ? EventSetMillisecondTimer(200) : EventSetTimer(PollEverySeconds);
   return timer ? INIT_SUCCEEDED : INIT_FAILED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
}

string Flag(const bool value)
{
   return value ? "true" : "false";
}

string Number(const double value, const int digits = 8)
{
   return DoubleToString(value, digits);
}

void Utf8(const string value, uchar &bytes[])
{
   int count = StringToCharArray(value, bytes, 0, WHOLE_ARRAY, CP_UTF8);
   ArrayResize(bytes, MathMax(0, count - 1));
}

string Sign(const string value)
{
   uchar key[], message[], empty[], digest[], inner[], outer[];
   Utf8(signingKey, key);
   Utf8(value, message);
   if(ArraySize(key) > 64)
      return "";
   ArrayResize(inner, 64 + ArraySize(message));
   ArrayResize(outer, 96);
   for(int i = 0; i < 64; ++i)
   {
      uchar byte = i < ArraySize(key) ? key[i] : 0;
      inner[i] = (uchar)(byte ^ 0x36);
      outer[i] = (uchar)(byte ^ 0x5c);
   }
   ArrayCopy(inner, message, 64);
   if(CryptEncode(CRYPT_HASH_SHA256, inner, empty, digest) != 32)
      return "";
   ArrayCopy(outer, digest, 64);
   if(CryptEncode(CRYPT_HASH_SHA256, outer, empty, digest) != 32)
      return "";
   string result = "";
   for(int i = 0; i < 32; ++i)
      result += StringFormat("%02x", (int)digest[i]);
   return result;
}

bool SameSignature(const string actual, const string expected)
{
   if(StringLen(actual) != 64 || StringLen(expected) != 64)
      return false;
   int difference = 0;
   for(int i = 0; i < 64; ++i)
      difference |= StringGetCharacter(actual, i) ^ StringGetCharacter(expected, i);
   return difference == 0;
}

bool SessionOpen()
{
   MqlDateTime t;
   if(!TimeTradeServer(t))
      return false;
   int elapsed = t.hour * 3600 + t.min * 60 + t.sec;
   for(uint index = 0; index < 24; ++index)
   {
      datetime from, to;
      if(!SymbolInfoSessionTrade(_Symbol, (ENUM_DAY_OF_WEEK)t.day_of_week, index, from, to))
         break;
      if(elapsed >= (int)from && elapsed < (int)to)
         return true;
   }
   return false;
}

string Bars(const ENUM_TIMEFRAMES tf, const long serverShift, const int countRequested = 220)
{
   MqlRates bars[];
   int count = CopyRates(_Symbol, tf, 1, countRequested, bars);
   string output = "[";
   for(int i = 0; i < count; ++i)
   {
      if(i > 0)
         output += ",";
      output += StringFormat("{\"t\":%I64d,\"o\":%s,\"h\":%s,\"l\":%s,\"c\":%s,\"v\":%I64d}",
                             (long)bars[i].time - serverShift, Number(bars[i].open, _Digits),
                             Number(bars[i].high, _Digits), Number(bars[i].low, _Digits),
                             Number(bars[i].close, _Digits), bars[i].tick_volume);
   }
   return output + "]";
}

string CurrentBar(const ENUM_TIMEFRAMES tf, const long serverShift, const datetime now)
{
   MqlRates bars[];
   if(CopyRates(_Symbol, tf, 0, 1, bars) != 1)
      return "null";
   long opened = (long)bars[0].time - serverShift;
   if(opened + PeriodSeconds(tf) <= (long)now || opened > (long)now + 2)
      return "null";
   return StringFormat("{\"t\":%I64d,\"o\":%s,\"h\":%s,\"l\":%s,\"c\":%s,\"v\":%I64d}", opened,
                       Number(bars[0].open, _Digits), Number(bars[0].high, _Digits),
                       Number(bars[0].low, _Digits), Number(bars[0].close, _Digits), bars[0].tick_volume);
}

string CalendarText(const string inputText)
{
   string text = StringSubstr(inputText, 0, 180);
   StringReplace(text, "\\", "\\\\");
   StringReplace(text, "\"", "\\\"");
   StringReplace(text, "\r", " ");
   StringReplace(text, "\n", " ");
   StringReplace(text, "\t", " ");
   return "\"" + text + "\"";
}

string CalendarMetric(const double value, const bool available)
{
   return available && MathIsValidNumber(value) ? DoubleToString(value, 6) : "null";
}

string CalendarSnapshot(const datetime now)
{
   datetime server = TimeTradeServer();
   if(server <= 0 || !TerminalInfoInteger(TERMINAL_CONNECTED))
      return "";
   long shift = (long)MathRound((double)(server - now) / 900.0) * 900;
   datetime horizon = server + 48 * 3600;
   MqlCalendarValue values[];
   ResetLastError();
   int count = CalendarValueHistory(values, server - 12 * 3600, horizon);
   if(count < 0 || GetLastError() != 0)
      return "";
   string result = "[";
   int included = 0;
   for(int i = 0; i < count && !IsStopped(); ++i)
   {
      MqlCalendarEvent event;
      MqlCalendarCountry country;
      if(!CalendarEventById(values[i].event_id, event) ||
         (event.importance != CALENDAR_IMPORTANCE_HIGH && event.importance != CALENDAR_IMPORTANCE_MODERATE) ||
         !CalendarCountryById(event.country_id, country))
         continue;
      string currency = country.currency;
      if(StringFind("|USD|GBP|EUR|JPY|AUD|NZD|CAD|CHF|CNY|", "|" + currency + "|") < 0)
         continue;
      if(included > 0)
         result += ",";
      long stamp = (long)values[i].time - shift;
      result += StringFormat("{\"t\":%I64d,\"title\":%s,\"source\":\"MT5 Economic Calendar\","
                             "\"currency\":\"%s\",\"importance\":\"%s\",\"timed\":%s,"
                             "\"actual\":%s,\"forecast\":%s,\"previous\":%s}",
                             stamp, CalendarText(event.name), currency,
                             event.importance == CALENDAR_IMPORTANCE_HIGH ? "high" : "medium",
                             event.time_mode == CALENDAR_TIMEMODE_DATETIME ? "true" : "false",
                             CalendarMetric(values[i].GetActualValue(), stamp <= (long)now && values[i].HasActualValue()),
                             CalendarMetric(values[i].GetForecastValue(), values[i].HasForecastValue()),
                             CalendarMetric(values[i].GetPreviousValue(), values[i].HasPreviousValue()));
      included++;
      if(included > 160 || StringLen(result) > 25000)
         return "";
   }
   if(IsStopped())
      return "";
   return StringFormat("{\"source\":\"MT5 Economic Calendar\",\"observed_at\":%I64d,\"valid_until\":%I64d,"
                       "\"coverage_until\":%I64d,\"events\":%s]}",
                       (long)now, (long)now + 240, (long)horizon - shift, result);
}

// Rebuilt on a timer, not per poll: the snapshot is sent every few seconds but stays valid for 240.
string LocalCalendar(const datetime now)
{
   if(calendarCache != "" && GetTickCount64() < calendarNextBuild)
      return calendarCache;
   string fresh = CalendarSnapshot(now);
   if(fresh != "")
   {
      calendarCache = fresh;
      calendarNextBuild = GetTickCount64() + (ulong)CalendarFullRefreshSeconds * 1000;
   }
   else
      calendarNextBuild = GetTickCount64() + (ulong)CalendarRetrySeconds * 1000;
   return calendarCache;
}

string Positions(const long serverShift)
{
   string json = "[";
   for(int i = 0; i < PositionsTotal(); ++i)
   {
      ulong id = PositionGetTicket(i);
      if(id == 0)
         continue;
      if(StringLen(json) > 1)
         json += ",";
      bool managed = PositionGetString(POSITION_SYMBOL) == _Symbol &&
                     (ulong)PositionGetInteger(POSITION_MAGIC) == Magic;
      double commission = 0.0;
      if(managed && HistorySelectByPosition((ulong)PositionGetInteger(POSITION_IDENTIFIER)))
      {
         double entryVolume = 0.0;
         for(int n = 0; n < HistoryDealsTotal(); ++n)
         {
            ulong deal = HistoryDealGetTicket(n);
            if(HistoryDealGetInteger(deal, DEAL_ENTRY) != DEAL_ENTRY_IN)
               continue;
            entryVolume += HistoryDealGetDouble(deal, DEAL_VOLUME);
            commission += HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_FEE);
         }
         if(entryVolume > 0)
            commission *= MathMin(1.0, PositionGetDouble(POSITION_VOLUME) / entryVolume);
      }
      json += StringFormat("{\"ticket\":\"%I64u\",\"managed\":%s,\"side\":\"%s\",\"lots\":%s,"
                           "\"open\":%s,\"sl\":%s,\"tp\":%s,\"profit\":%s,\"swap\":%s,\"commission\":%s,"
                           "\"command_id\":\"%s\",\"opened_at\":%I64d}",
                           id, Flag(managed), PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? "BUY" : "SELL",
                           Number(PositionGetDouble(POSITION_VOLUME)), Number(PositionGetDouble(POSITION_PRICE_OPEN)),
                           Number(PositionGetDouble(POSITION_SL)), Number(PositionGetDouble(POSITION_TP)),
                           Number(PositionGetDouble(POSITION_PROFIT), 2), Number(PositionGetDouble(POSITION_SWAP), 2),
                           Number(commission, 2), managed ? PositionCommand() : "",
                           PositionGetInteger(POSITION_TIME) - serverShift);
   }
   return json + "]";
}

struct TradeEntry
{
   ulong position;
   long time;
   double volume;
   double weightedPrice;
   double fees;
};

int FindEntry(TradeEntry &entries[], const ulong position)
{
   for(int i = 0; i < ArraySize(entries); ++i)
      if(entries[i].position == position)
         return i;
   return -1;
}

string Deals(const datetime server, const long serverShift)
{
   string json = "[";
   if(!HistorySelect(server - 14 * 86400, server + 1))
      return "[]";
   TradeEntry entries[];
   for(int i = 0; i < HistoryDealsTotal(); ++i)
   {
      ulong id = HistoryDealGetTicket(i);
      if(id == 0 || (ulong)HistoryDealGetInteger(id, DEAL_MAGIC) != Magic ||
         HistoryDealGetString(id, DEAL_SYMBOL) != _Symbol || HistoryDealGetInteger(id, DEAL_ENTRY) != DEAL_ENTRY_IN)
         continue;
      ulong position = (ulong)HistoryDealGetInteger(id, DEAL_POSITION_ID);
      int index = FindEntry(entries, position);
      if(index < 0)
      {
         index = ArraySize(entries);
         if(ArrayResize(entries, index + 1, 100) != index + 1)
            break;
         entries[index].position = position;
         entries[index].time = HistoryDealGetInteger(id, DEAL_TIME) - serverShift;
         entries[index].volume = 0;
         entries[index].weightedPrice = 0;
         entries[index].fees = 0;
      }
      double volume = HistoryDealGetDouble(id, DEAL_VOLUME);
      entries[index].volume += volume;
      entries[index].weightedPrice += volume * HistoryDealGetDouble(id, DEAL_PRICE);
      entries[index].fees += HistoryDealGetDouble(id, DEAL_COMMISSION) + HistoryDealGetDouble(id, DEAL_FEE);
   }
   int included = 0;
   for(int i = HistoryDealsTotal() - 1; i >= 0 && included < 250; --i)
   {
      ulong id = HistoryDealGetTicket(i);
      long side = HistoryDealGetInteger(id, DEAL_TYPE);
      long direction = HistoryDealGetInteger(id, DEAL_ENTRY);
      if(id == 0 || HistoryDealGetString(id, DEAL_SYMBOL) != _Symbol ||
         (direction != DEAL_ENTRY_OUT && direction != DEAL_ENTRY_OUT_BY) ||
         (side != DEAL_TYPE_BUY && side != DEAL_TYPE_SELL))
         continue;
      ulong position = (ulong)HistoryDealGetInteger(id, DEAL_POSITION_ID);
      int index = FindEntry(entries, position);
      if(index < 0 && (ulong)HistoryDealGetInteger(id, DEAL_MAGIC) != Magic)
         continue;
      double net = HistoryDealGetDouble(id, DEAL_PROFIT) + HistoryDealGetDouble(id, DEAL_SWAP) +
                   HistoryDealGetDouble(id, DEAL_COMMISSION) + HistoryDealGetDouble(id, DEAL_FEE);
      string entry = "";
      if(index >= 0 && entries[index].volume > 0)
      {
         double fraction = MathMin(1.0, HistoryDealGetDouble(id, DEAL_VOLUME) / entries[index].volume);
         net += entries[index].fees * fraction;
         entry = StringFormat(",\"entry_at\":%I64d,\"entry_price\":%s", entries[index].time,
                              Number(entries[index].weightedPrice / entries[index].volume, _Digits));
      }
      if(included++ > 0)
         json += ",";
      json += StringFormat("{\"ticket\":\"%I64u\",\"t\":%I64d,\"net\":%s,\"side\":\"%s\","
                           "\"price\":%s,\"position_id\":\"%I64u\"%s}",
                           id, HistoryDealGetInteger(id, DEAL_TIME) - serverShift, Number(net, 2),
                           side == DEAL_TYPE_SELL ? "BUY" : "SELL",
                           Number(HistoryDealGetDouble(id, DEAL_PRICE), _Digits), position, entry);
   }
   return json + "]";
}

string Snapshot(const datetime now)
{
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick) || tick.bid <= 0 || tick.ask < tick.bid)
      return "";
   datetime server = TimeTradeServer();
   if(server <= 0)
      return "";
   long shift = (long)MathRound((double)(server - now) / 900.0) * 900;
   double buyMargin = 0.0, sellMargin = 0.0;
   double minVolume = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(minVolume <= 0 || !OrderCalcMargin(ORDER_TYPE_BUY, _Symbol, minVolume, tick.ask, buyMargin) ||
      !OrderCalcMargin(ORDER_TYPE_SELL, _Symbol, minVolume, tick.bid, sellMargin))
      return "";
   string data = StringFormat("{\"mode\":\"demo\",\"broker\":\"Exness\",\"currency\":\"USD\","
                              "\"symbol\":\"%s\",\"t\":%I64d,\"tick_time\":%I64d,\"bid\":%s,\"ask\":%s,"
                              "\"connected\":true,\"trade_allowed\":%s,\"session_open\":%s,\"hedging\":%s,"
                              "\"balance\":%s,\"equity\":%s,\"free_margin\":%s,\"pending\":%d,",
                              _Symbol, (long)now, (long)tick.time - shift, Number(tick.bid, _Digits),
                              Number(tick.ask, _Digits), Flag(DemoPermission()), Flag(SessionOpen()), Flag(HedgeAccount()),
                              Number(AccountInfoDouble(ACCOUNT_BALANCE), 2),
                              Number(AccountInfoDouble(ACCOUNT_EQUITY), 2),
                              Number(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2), OrdersTotal());
   data += StringFormat("\"contract\":{\"tick\":%s,\"tick_profit\":%s,\"tick_loss\":%s,"
                        "\"volume_min\":%s,\"volume_max\":%s,\"volume_step\":%s,"
                        "\"stop_distance\":%s,\"margin_per_lot\":%s},",
                        Number(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE)),
                        Number(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE_PROFIT)),
                        Number(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE_LOSS)),
                        Number(minVolume), Number(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX)),
                        Number(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP)),
                        Number(SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point),
                        Number(MathMax(buyMargin, sellMargin) / minVolume));
   data += "\"positions\":" + Positions(shift) + ",\"deals\":" + Deals(server, shift);
   data += ",\"candles\":{\"M1\":" + Bars(PERIOD_M1, shift) + ",\"M5\":" + Bars(PERIOD_M5, shift) + ",\"M15\":" + Bars(PERIOD_M15, shift);
   data += ",\"H1\":" + Bars(PERIOD_H1, shift) + ",\"H4\":" + Bars(PERIOD_H4, shift) + "}";
   data += ",\"forming\":{\"M1\":" + CurrentBar(PERIOD_M1, shift, now) +
           ",\"M5\":" + CurrentBar(PERIOD_M5, shift, now) +
           ",\"M15\":" + CurrentBar(PERIOD_M15, shift, now) +
           ",\"H1\":" + CurrentBar(PERIOD_H1, shift, now) +
           ",\"H4\":" + CurrentBar(PERIOD_H4, shift, now) + "}";
   archiveOffered = 0;
   if(LocalFileTransport)
   {
      string calendar = LocalCalendar(now);
      if(StringLen(calendar) > 0)
         data += ",\"calendar\":" + calendar;
      if(now - lastArchive >= 120 && StringLen(data) < 105000)
      {
         // One archive per cycle keeps the payload inside the relay limit.
         string archive = Bars(ArchivePeriods[archiveTurn], shift, 600);
         if(StringLen(archive) > 2 && StringLen(data) + StringLen(archive) < 150000)
         {
            data += ",\"" + ArchiveFields[archiveTurn] + "\":" + archive;
            archiveOffered = now;
         }
      }
   }
   if(ackId != "")
      data += StringFormat(",\"ack\":{\"id\":\"%s\",\"status\":\"%s\",\"code\":%u}", ackId, ackStatus, ackCode);
   return data + "}";
}

bool CloseManagedPosition(const ulong ticket)
{
   for(int attempt = 0; attempt < 3; ++attempt)
   {
      if(!DemoPermission() || !PositionSelectByTicket(ticket) ||
         (ulong)PositionGetInteger(POSITION_MAGIC) != Magic || PositionGetString(POSITION_SYMBOL) != _Symbol)
         return false;
      MqlTick quote;
      if(!SymbolInfoTick(_Symbol, quote) || quote.bid <= 0 || quote.ask < quote.bid ||
         _Point <= 0 || TimeTradeServer() - quote.time > 10)
         return false;
      ulong deviation = (ulong)MathMax(10.0, MathMin(250.0, MathCeil((quote.ask - quote.bid) / _Point)));
      bool submitted = trade.PositionClose(ticket, deviation);
      uint result = trade.ResultRetcode();
      ackCode = result;
      if(result != TRADE_RETCODE_REQUOTE && result != TRADE_RETCODE_PRICE_CHANGED)
         return submitted;
      if(attempt < 2)
         Sleep(120);
   }
   return false;
}

void Act(const string command)
{
   if(command == "WAIT" || !DemoPermission())
      return;
   string fields[];
   if(StringSplit(command, '|', fields) != 12 || StringLen(fields[0]) != 24 ||
      TimeGMT() > (datetime)StringToInteger(fields[2]))
      return;
   string id = fields[0];
   string replayKey = "GoldAI.Command." + id;
   if(GlobalVariableCheck(replayKey))
      return;
   if(GlobalVariableSet(replayKey, (double)TimeGMT()) == 0)
      return;
   GlobalVariablesFlush();
   ackId = id;
   ackStatus = "REJECTED";
   ackCode = 0;
   bool submitted = false;
   trade.SetDeviationInPoints(10);
   if(fields[1] == "CLOSE")
   {
      ulong ticket = (ulong)StringToInteger(fields[11]);
      if(!PositionSelectByTicket(ticket) || (ulong)PositionGetInteger(POSITION_MAGIC) != Magic ||
         PositionGetString(POSITION_SYMBOL) != _Symbol)
         return;
      submitted = CloseManagedPosition(ticket);
   }
   else if(fields[1] == "BUY" || fields[1] == "SELL")
   {
      bool buy = fields[1] == "BUY";
      MqlTick tick;
      double lots = StringToDouble(fields[3]), sl = StringToDouble(fields[4]), tp = StringToDouble(fields[5]);
      double budget = StringToDouble(fields[6]), cost = StringToDouble(fields[7]);
      double marginFloor = StringToDouble(fields[8]), maxSpread = StringToDouble(fields[9]);
      int adverseTicks = (int)StringToInteger(fields[10]);
      ulong companion = (ulong)StringToInteger(fields[11]);
      int positions = PositionsTotal();
      bool companionAllowed = positions == 1 && companion != 0 && HedgeAccount() &&
                              PositionSelectByTicket(companion) && (ulong)PositionGetInteger(POSITION_MAGIC) == Magic &&
                              PositionGetString(POSITION_SYMBOL) == _Symbol && PositionCommand() != "";
      if((positions != 0 && !companionAllowed) || OrdersTotal() != 0 || !SessionOpen() || lots <= 0 ||
         sl <= 0 || tp <= 0 || budget <= 0 || budget > 5 || cost < 0 ||
         adverseTicks < 0 || adverseTicks > 1000 || !SymbolInfoTick(_Symbol, tick) ||
         tick.ask - tick.bid > maxSpread || TimeTradeServer() - tick.time > 30)
         return;
      double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
      double brokerStop = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
      if(tickSize <= 0 || (buy && (sl >= tick.bid - brokerStop || tp <= tick.ask + brokerStop)) ||
         (!buy && (sl <= tick.ask + brokerStop || tp >= tick.bid - brokerStop)))
         return;
      ENUM_ORDER_TYPE kind = buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      double requested = buy ? tick.ask : tick.bid;
      double adverse = requested + (buy ? 1.0 : -1.0) * adverseTicks * tickSize;
      double result = 0.0, margin = 0.0;
      if(!OrderCalcProfit(kind, _Symbol, lots, adverse, sl, result) || result >= 0 ||
         -result + cost * lots > budget + 1e-8 ||
         !OrderCalcMargin(kind, _Symbol, lots, requested, margin) ||
         AccountInfoDouble(ACCOUNT_MARGIN_FREE) - margin < marginFloor)
         return;
      trade.SetDeviationInPoints((ulong)MathCeil(adverseTicks * tickSize / _Point));
      trade.SetTypeFillingBySymbol(_Symbol);
      submitted = buy ? trade.Buy(lots, _Symbol, requested, sl, tp, "GA" + id) :
                        trade.Sell(lots, _Symbol, requested, sl, tp, "GA" + id);
   }
   if(fields[1] != "CLOSE")
      ackCode = trade.ResultRetcode();
   if(submitted && ackCode == TRADE_RETCODE_DONE)
      ackStatus = "FILLED";
   else if(ackCode == TRADE_RETCODE_DONE_PARTIAL || ackCode == TRADE_RETCODE_PLACED ||
           ackCode == TRADE_RETCODE_TIMEOUT || ackCode == TRADE_RETCODE_CONNECTION)
      ackStatus = "UNKNOWN";
}

bool HandleReply(const string reply, const string nonce)
{
   string lines[];
   if(StringSplit(reply, '\n', lines) != 4 ||
      lines[2] != nonce || MathAbs((double)(TimeGMT() - StringToInteger(lines[1]))) > 30)
      return false;
   string payload = lines[1] + "\n" + lines[2] + "\n" + lines[3];
   if(!SameSignature(lines[0], Sign("GOLD1\nreply\n" + lines[1] + "\n" + nonce + "\n" + payload)))
      return false;
   Act(lines[3]);
   return true;
}

void ReadLocalReply()
{
   if(pendingNonce == "")
      return;
   int file = FileOpen(LocalReply, FILE_READ | FILE_BIN | FILE_COMMON | FILE_SHARE_READ);
   if(file == INVALID_HANDLE)
      return;
   ulong length = FileSize(file);
   uchar bytes[];
   bool loaded = length > 0 && length < 2048 && FileReadArray(file, bytes, 0, (int)length) == (uint)length;
   FileClose(file);
   if(loaded && HandleReply(CharArrayToString(bytes, 0, WHOLE_ARRAY, CP_UTF8), pendingNonce))
      pendingNonce = "";
}

bool PublishLocal(const string message, const string destination)
{
   string temporary = StringFormat("%s-%I64d.tmp", destination, ChartID());
   int file = FileOpen(temporary, FILE_WRITE | FILE_BIN | FILE_COMMON);
   if(file == INVALID_HANDLE)
      return false;
   uchar bytes[];
   Utf8(message, bytes);
   bool complete = FileWriteArray(file, bytes, 0, WHOLE_ARRAY) == (uint)ArraySize(bytes);
   FileClose(file);
   return complete && FileMove(temporary, FILE_COMMON, destination, FILE_COMMON | FILE_REWRITE);
}

void OnTick()
{
   ulong pulse = GetTickCount64();
   if(!LocalFileTransport || pulse - lastQuotePulse < 125 || !DemoAccount())
      return;
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick) || tick.time_msc <= 0 || tick.bid <= 0 || tick.ask < tick.bid ||
      (tick.time_msc == previousQuoteTime && tick.bid == previousBid && tick.ask == previousAsk))
      return;
   datetime now = TimeGMT();
   datetime server = TimeTradeServer();
   if(server <= 0)
      return;
   long shift = (long)MathRound((double)(server - now) / 900.0) * 900;
   string nonce = StringFormat("%I64d-%I64d-%I64u", (long)now, ChartID(), GetMicrosecondCount());
   string stamp = IntegerToString((long)now);
   string body = StringFormat("{\"symbol\":\"%s\",\"broker_ms\":%I64d,\"bid\":%s,\"ask\":%s,"
                              "\"digits\":%d,\"point\":%s,\"forming\":{",
                              _Symbol, tick.time_msc, Number(tick.bid, _Digits), Number(tick.ask, _Digits),
                              _Digits, Number(_Point));
   body += "\"M1\":" + CurrentBar(PERIOD_M1, shift, now) + ",\"M5\":" + CurrentBar(PERIOD_M5, shift, now) + ",\"M15\":" + CurrentBar(PERIOD_M15, shift, now) +
           ",\"H1\":" + CurrentBar(PERIOD_H1, shift, now) + ",\"H4\":" + CurrentBar(PERIOD_H4, shift, now) + "}}";
   string signed = Sign("GOLD1\nquote\n" + stamp + "\n" + nonce + "\n" + body);
   if(signed != "" && PublishLocal(stamp + "\n" + nonce + "\n" + signed + "\n" + body, LocalQuote))
   {
      lastQuotePulse = pulse;
      previousQuoteTime = tick.time_msc;
      previousBid = tick.bid;
      previousAsk = tick.ask;
   }
}

void OnTimer()
{
   if(!DemoAccount() || !TerminalInfoInteger(TERMINAL_CONNECTED))
      return;
   if(LocalFileTransport)
   {
      ReadLocalReply();
      ulong interval = (ulong)PollEverySeconds * 1000;
      if(pendingNonce != "")
         interval += 2500;
      if(lastLocalPulse != 0 && GetTickCount64() - lastLocalPulse < interval)
         return;
      lastLocalPulse = GetTickCount64();
   }
   datetime now = TimeGMT();
   string body = Snapshot(now);
   if(body == "")
      return;
   string nonce = StringFormat("%I64d-%I64d-%I64u", (long)now, ChartID(), GetMicrosecondCount());
   string stamp = IntegerToString((long)now);
   string signed = Sign("GOLD1\npoll\n" + stamp + "\n" + nonce + "\n" + body);
   if(signed == "")
      return;
   if(LocalFileTransport)
   {
      if(PublishLocal(stamp + "\n" + nonce + "\n" + signed + "\n" + body, LocalRequest))
      {
         pendingNonce = nonce;
         if(archiveOffered != 0)
         {
            lastArchive = archiveOffered;
            archiveTurn = (archiveTurn + 1) % 3;
         }
      }
      return;
   }
   string headers = "Content-Type: application/json\r\nX-Gold-Time: " + stamp +
                    "\r\nX-Gold-Nonce: " + nonce + "\r\nX-Gold-Signature: " + signed + "\r\n";
   uchar utf8[];
   char request[], response[];
   Utf8(body, utf8);
   ArrayCopy(request, utf8);
   string responseHeaders;
   ResetLastError();
   int status = WebRequest("POST", BridgeOrigin + Endpoint, headers, 5000, request, response, responseHeaders);
   if(status != 200)
   {
      Print("Gold AI heartbeat failed. HTTP ", status, ", MT5 error ", GetLastError());
      return;
   }
   ArrayCopy(utf8, response);
   ArrayResize(utf8, ArraySize(response));
   HandleReply(CharArrayToString(utf8, 0, WHOLE_ARRAY, CP_UTF8), nonce);
}
